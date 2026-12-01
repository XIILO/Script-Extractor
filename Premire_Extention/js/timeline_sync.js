/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * TimelineSync: Neo phụ đề theo toạ độ nguồn media (srcMedia, srcStartMs, srcEndMs)
 * để tự động đồng bộ lại vị trí & thời lượng các khối phụ đề sau khi AutoCut, Ripple Delete,
 * Razor hoặc chỉnh sửa/Undo trực tiếp trên Timeline Premiere Pro.
 */
(function(window) {
    'use strict';

    function normPath(p) {
        if (!p || typeof p !== 'string') return '';
        return p.trim().split('\\').join('/').toLowerCase();
    }

    function clipTopologyFingerprint(clips) {
        if (!clips || clips.length === 0) return '';
        return clips.map(function(c) {
            return [
                normPath(c.mediaPath || ''),
                Math.round((c.startSec || 0) * 100),
                Math.round((c.durationSec || 0) * 100),
                Math.round((c.inSec || 0) * 100),
                Math.round((c.outSec || 0) * 100)
            ].join('|');
        }).join(';');
    }

    function findMatchingClipForBlock(block, clips) {
        if (!clips || clips.length === 0) return null;
        var midMs = Math.round(((block.startMs || 0) + (block.endMs || 0)) * 0.5);
        var bestClip = null;
        var bestDist = Infinity;

        for (var i = 0; i < clips.length; i++) {
            var c = clips[i];
            var cs = Math.round((c.startSec || 0) * 1000);
            var ce = cs + Math.round((c.durationSec || 0) * 1000);
            if (midMs >= cs && midMs <= ce) {
                return c;
            }
            var dist = (midMs < cs) ? (cs - midMs) : (midMs - ce);
            if (dist < bestDist) {
                bestDist = dist;
                bestClip = c;
            }
        }
        return bestClip;
    }

    function anchorBlocksToClips(blocks, clips) {
        if (!blocks || blocks.length === 0) return [];
        if (!clips || clips.length === 0) {
            return JSON.parse(JSON.stringify(blocks));
        }

        return blocks.map(function(b) {
            var copy = JSON.parse(JSON.stringify(b));
            var clip = findMatchingClipForBlock(copy, clips);
            if (clip && clip.mediaPath) {
                var clipStartMs = Math.round((clip.startSec || 0) * 1000);
                var clipInMs = Math.round((clip.inSec || 0) * 1000);
                var sSrc = Math.max(0, clipInMs + ((copy.startMs || 0) - clipStartMs));
                var eSrc = Math.max(sSrc + 60, clipInMs + ((copy.endMs || 0) - clipStartMs));
                copy.srcMedia = normPath(clip.mediaPath);
                copy.srcStartMs = sSrc;
                copy.srcEndMs = eSrc;
            }
            return copy;
        });
    }

    function projectBlocksOntoClips(anchoredBlocks, liveClips) {
        if (!anchoredBlocks || anchoredBlocks.length === 0) {
            return { blocks: [], removedCount: 0 };
        }
        if (!liveClips || liveClips.length === 0) {
            return { blocks: [], removedCount: anchoredBlocks.length };
        }

        var projected = [];
        var removedCount = 0;

        for (var i = 0; i < anchoredBlocks.length; i++) {
            var b = anchoredBlocks[i];
            if (!b.srcMedia || b.srcStartMs === undefined || b.srcEndMs === undefined) {
                projected.push(JSON.parse(JSON.stringify(b)));
                continue;
            }

            var bDur = Math.max(1, b.srcEndMs - b.srcStartMs);
            var minOverlap = Math.min(60, Math.max(20, Math.round(bDur * 0.25)));
            var matchedAny = false;

            for (var ci = 0; ci < liveClips.length; ci++) {
                var c = liveClips[ci];
                if (normPath(c.mediaPath || '') !== b.srcMedia) continue;

                var cStartMs = Math.round((c.startSec || 0) * 1000);
                var cInMs = Math.round((c.inSec || 0) * 1000);
                var cDurMs = Math.round((c.durationSec || 0) * 1000);
                var cOutMs = (c.outSec !== undefined && c.outSec > c.inSec)
                    ? Math.round(c.outSec * 1000)
                    : (cInMs + cDurMs);

                var ovStart = Math.max(b.srcStartMs, cInMs);
                var ovEnd = Math.min(b.srcEndMs, cOutMs);
                if ((ovEnd - ovStart) < minOverlap) continue;

                matchedAny = true;
                var newStartMs = Math.max(0, cStartMs + (ovStart - cInMs));
                var newEndMs = Math.max(newStartMs + 60, cStartMs + (ovEnd - cInMs));

                var copy = JSON.parse(JSON.stringify(b));
                copy.startMs = newStartMs;
                copy.endMs = newEndMs;
                copy.srcStartMs = ovStart;
                copy.srcEndMs = ovEnd;
                if (matchedAny && projected.length > 0 && copy.id === b.id) {
                    copy.id = (b.id || Date.now()) + '_' + ci;
                }
                projected.push(copy);
            }

            if (!matchedAny) {
                removedCount++;
            }
        }

        projected.sort(function(a, b) {
            if (a.startMs !== b.startMs) return a.startMs - b.startMs;
            return a.endMs - b.endMs;
        });

        return { blocks: projected, removedCount: removedCount };
    }

    function remapBlocksAfterRippleGaps(blocks, gapRanges) {
        if (!blocks || blocks.length === 0 || !gapRanges || gapRanges.length === 0) {
            return blocks ? JSON.parse(JSON.stringify(blocks)) : [];
        }

        var gaps = gapRanges.map(function(g) {
            var gs = Math.round((g.startSec || 0) * 1000);
            var ge = Math.round((g.endSec || 0) * 1000);
            return { s: Math.min(gs, ge), e: Math.max(gs, ge) };
        }).filter(function(g) {
            return g.e > g.s;
        }).sort(function(a, b) {
            return a.s - b.s;
        });

        function shiftTime(tMs) {
            var removed = 0;
            for (var i = 0; i < gaps.length; i++) {
                var g = gaps[i];
                if (tMs <= g.s) break;
                if (tMs >= g.e) {
                    removed += (g.e - g.s);
                } else {
                    removed += (tMs - g.s);
                    break;
                }
            }
            return Math.max(0, tMs - removed);
        }

        var out = [];
        for (var bi = 0; bi < blocks.length; bi++) {
            var b = blocks[bi];
            var ns = shiftTime(b.startMs || 0);
            var ne = shiftTime(b.endMs || 0);
            if ((ne - ns) < 40) continue;
            var copy = JSON.parse(JSON.stringify(b));
            copy.startMs = ns;
            copy.endMs = ne;
            out.push(copy);
        }
        return out;
    }

    window.TimelineSync = {
        normPath: normPath,
        clipTopologyFingerprint: clipTopologyFingerprint,
        anchorBlocksToClips: anchorBlocksToClips,
        projectBlocksOntoClips: projectBlocksOntoClips,
        remapBlocksAfterRippleGaps: remapBlocksAfterRippleGaps
    };
})(window);
