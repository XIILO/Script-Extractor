/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * SrtParser Module: Chịu trách nhiệm bóc tách, khử lỗi chồng chéo và đóng gói định dạng SRT chuẩn.
 */
(function(window) {
    'use strict';

    var SrtParser = {
        parseSrtText: function(srtText) {
            if (!srtText) return [];
            var normalized = srtText.split('\r\n').join('\n').split('\r').join('\n');
            var rawChunks = normalized.trim().split(/\n\s*\n/);
            var parsed = [];
            var timeRegex = /(\d{1,2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{3})/;

            rawChunks.forEach(function(chunk, idx) {
                var lines = chunk.split('\n').map(function(l) { return l.trim(); }).filter(Boolean);
                if (lines.length < 2) return;
                var timeIdx = -1;
                var match = null;
                for (var i = 0; i < lines.length; i++) {
                    match = timeRegex.exec(lines[i]);
                    if (match) { timeIdx = i; break; }
                }
                if (timeIdx === -1 || !match) return;
                var text = lines.slice(timeIdx + 1).join('\n').trim();
                if (!text) return;

                var sMs = window.TimeUtils.srtTimeToMs(match[1]);
                var eMs = window.TimeUtils.srtTimeToMs(match[2]);
                if (eMs <= sMs) eMs = sMs + 500;

                parsed.push({
                    id: idx + 1,
                    startMs: sMs,
                    endMs: eMs,
                    text: text
                });
            });
            return this.sanitizeBlocks(parsed);
        },

        sanitizeBlocks: function(sourceBlocks) {
            if (!sourceBlocks || sourceBlocks.length === 0) return [];
            sourceBlocks.sort(function(a, b) { return a.startMs - b.startMs; });

            var valid = [];
            var lastEnd = -1;

            for (var i = 0; i < sourceBlocks.length; i++) {
                var b = sourceBlocks[i];
                var txt = (b.text || '').trim();
                if (!txt) continue;

                var s = Math.max(0, b.startMs);
                var e = Math.max(s + 100, b.endMs);

                if (s < lastEnd) {
                    s = lastEnd + 10;
                    if (e <= s) e = s + 100;
                }

                var item = {
                    id: valid.length + 1,
                    startMs: s,
                    endMs: e,
                    text: txt
                };
                if (b.trackIndex !== undefined) item.trackIndex = b.trackIndex;
                if (b.clipIndex !== undefined) item.clipIndex = b.clipIndex;
                if (b.trackType !== undefined) item.trackType = b.trackType;
                if (b._clipIdx !== undefined) item._clipIdx = b._clipIdx;
                if (b._srcStartMs !== undefined) item._srcStartMs = b._srcStartMs;
                if (b._srcEndMs !== undefined) item._srcEndMs = b._srcEndMs;
                valid.push(item);
                lastEnd = e;
            }
            return valid;
        },

        buildSrtText: function(blocks) {
            var sanitized = this.sanitizeBlocks(blocks);
            var lines = [];
            sanitized.forEach(function(b, idx) {
                lines.push((idx + 1).toString());
                lines.push(window.TimeUtils.msToSrtTime(b.startMs) + ' --> ' + window.TimeUtils.msToSrtTime(b.endMs));
                lines.push(b.text.trim());
                lines.push('');
            });
            return '\uFEFF' + lines.join('\r\n');
        }
    };

    window.SrtParser = SrtParser;
})(window);
