/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/*global $, app, Folder, File*/

function setTimelinePlayhead(seconds) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false}';
        var seq = app.project.activeSequence;
        var targetSec = parseFloat(seconds) || 0.0;
        seq.setPlayerPosition(targetSec.toString());
        return '{"success":true}';
    } catch (e) {
        return '{"success":false,"error":"' + e.toString().replace(/"/g, "'") + '"}';
    }
}

function getTimelinePlayheadSeconds() {
    try {
        if (!app.project || !app.project.activeSequence) return '-1';
        var pt = app.project.activeSequence.getPlayerPosition();
        return pt ? pt.seconds.toString() : '-1';
    } catch (e) {
        return '-1';
    }
}

function scanAudioSources() {
    try {
        if (!app.project || !app.project.activeSequence) return '[]';
        var seq = app.project.activeSequence;
        var arr = [];

        // 1. Nguồn clip đang bôi đen (Multi-select)
        arr.push('{"id":"selection","label":"Các clip đang chọn (Multi-selection)"}');

        // 2. Toàn bộ từng Track Audio
        var aTracks = seq.audioTracks;
        var numAudio = aTracks ? (aTracks.numTracks || 0) : 0;
        for (var i = 0; i < numAudio; i++) {
            var trk = aTracks[i];
            var clipCount = (trk && trk.clips) ? (trk.clips.numItems || 0) : 0;
            arr.push('{"id":"track_' + i + '","label":"Track A' + (i + 1) + ' (Toàn bộ ' + clipCount + ' clips)"}');
        }

        // 3. Toàn bộ sequence (Tất cả Audio Tracks)
        if (numAudio > 1) {
            arr.push('{"id":"all_audio","label":"Tất cả Track Audio (Toàn bộ Sequence)"}');
        }

        // 4. Clip đơn lẻ tại Playhead
        arr.push('{"id":"playhead","label":"Chỉ clip tại Playhead"}');

        return '[' + arr.join(',') + ']';
    } catch (err) {
        return '[]';
    }
}

function getActiveMediaClipInfo(sourceId) {
    try {
        if (!app.project) return '{"success":false,"error":"Chưa mở Project."}';
        var seq = app.project.activeSequence;
        if (!seq) return '{"success":false,"error":"Chưa mở Sequence nào trên Timeline."}';

        var candidateItems = [];
        var playheadSec = 0;
        try {
            var pt = seq.getPlayerPosition();
            if (pt) playheadSec = pt.seconds;
        } catch (timeErr) {}

        if (sourceId === "selection" || !sourceId) {
            try {
                var selection = seq.getSelection();
                var selLen = selection ? (selection.length || selection.numItems || 0) : 0;
                for (var s = 0; s < selLen; s++) {
                    var itm = selection[s];
                    if (itm && !itm.disabled) {
                        candidateItems.push(itm);
                    }
                }
            } catch (selErr) {}

            var audTracks = seq.audioTracks;
            var totalAud = audTracks ? (audTracks.numTracks || 0) : 0;
            for (var a = 0; a < totalAud; a++) {
                var tAud = audTracks[a];
                var nClipsAud = (tAud && tAud.clips) ? (tAud.clips.numItems || 0) : 0;
                for (var ca = 0; ca < nClipsAud; ca++) {
                    var cItemAud = tAud.clips[ca];
                    if (cItemAud && !cItemAud.disabled && typeof cItemAud.isSelected === "function") {
                        if (cItemAud.isSelected()) {
                            candidateItems.push(cItemAud);
                        }
                    }
                }
            }
        }

        if (sourceId && sourceId.indexOf("track_") === 0) {
            var trackIdx = parseInt(sourceId.split("_")[1], 10);
            var aTracks = seq.audioTracks;
            if (aTracks && trackIdx >= 0 && trackIdx < aTracks.numTracks) {
                var selectedTrack = aTracks[trackIdx];
                var numClipsOnTrack = (selectedTrack && selectedTrack.clips) ? (selectedTrack.clips.numItems || 0) : 0;
                for (var c = 0; c < numClipsOnTrack; c++) {
                    var trackClip = selectedTrack.clips[c];
                    if (trackClip && !trackClip.disabled) {
                        candidateItems.push(trackClip);
                    }
                }
            }
        }

        if (sourceId === "all_audio") {
            var allATracks = seq.audioTracks;
            var numAll = allATracks ? (allATracks.numTracks || 0) : 0;
            for (var at = 0; at < numAll; at++) {
                var trkItem = allATracks[at];
                var nC = (trkItem && trkItem.clips) ? (trkItem.clips.numItems || 0) : 0;
                for (var ci = 0; ci < nC; ci++) {
                    var ac = trkItem.clips[ci];
                    if (ac && !ac.disabled) {
                        candidateItems.push(ac);
                    }
                }
            }
        }

        if (sourceId === "playhead" || candidateItems.length === 0) {
            var tracksToProbe = seq.audioTracks;
            var nProbe = tracksToProbe ? (tracksToProbe.numTracks || 0) : 0;
            for (var p = 0; p < nProbe; p++) {
                var pTrack = tracksToProbe[p];
                var numPClips = (pTrack && pTrack.clips) ? (pTrack.clips.numItems || 0) : 0;
                for (var pc = 0; pc < numPClips; pc++) {
                    var pClip = pTrack.clips[pc];
                    if (pClip && !pClip.disabled && pClip.start && pClip.end) {
                        if (pClip.start.seconds <= playheadSec && pClip.end.seconds >= playheadSec) {
                            candidateItems.push(pClip);
                            break;
                        }
                    }
                }
                if (candidateItems.length > 0) break;
            }
        }

        if (candidateItems.length === 0) {
            return '{"success":false,"error":"Không tìm thấy clip âm thanh nào tại nguồn đã chọn hoặc vị trí Playhead."}';
        }

        candidateItems.sort(function(a, b) {
            var aStart = (a.start) ? a.start.seconds : 0;
            var bStart = (b.start) ? b.start.seconds : 0;
            return aStart - bStart;
        });

        var uniqueClips = [];
        var seenKeys = {};

        for (var k = 0; k < candidateItems.length; k++) {
            var itemObj = candidateItems[k];
            if (!itemObj.projectItem || typeof itemObj.projectItem.getMediaPath !== "function") continue;
            var mediaPath = itemObj.projectItem.getMediaPath();
            if (!mediaPath || mediaPath.length === 0) continue;

            var startSec = itemObj.start ? itemObj.start.seconds : 0;
            var durSec = itemObj.duration ? itemObj.duration.seconds : 0;
            var inPointSec = itemObj.inPoint ? itemObj.inPoint.seconds : 0;
            var outPointSec = itemObj.outPoint ? itemObj.outPoint.seconds : 0;

            var dedupeKey = mediaPath + "_" + startSec.toFixed(2);
            if (seenKeys[dedupeKey]) continue;
            seenKeys[dedupeKey] = true;

            var safePth = mediaPath.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
            var safeNm = itemObj.name ? itemObj.name.replace(/\\/g, "\\\\").replace(/"/g, '\\"') : "Clip";

            uniqueClips.push('{"name":"' + safeNm + '","mediaPath":"' + safePth + '","startSec":' + startSec + ',"durationSec":' + durSec + ',"inPointSec":' + inPointSec + ',"outPointSec":' + outPointSec + '}');
        }

        if (uniqueClips.length === 0) {
            return '{"success":false,"error":"Không trích xuất được tệp âm thanh vật lý hợp lệ từ các clip đã chọn."}';
        }

        var firstCandidate = candidateItems[0];
        var firstItemPath = firstCandidate.projectItem.getMediaPath().replace(/\\/g, "\\\\").replace(/"/g, '\\"');
        var firstItemName = (firstCandidate.name || "Clip").replace(/\\/g, "\\\\").replace(/"/g, '\\"');
        var seqId = seq.sequenceID ? seq.sequenceID.toString() : seq.name;
        var safeSeqId = seqId.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
        var safeSeqName = seq.name.replace(/\\/g, "\\\\").replace(/"/g, '\\"');

        return '{"success":true,"count":' + uniqueClips.length + ',"clips":[' + uniqueClips.join(',') + '],"name":"' + firstItemName + '","mediaPath":"' + firstItemPath + '","startSec":' + (firstCandidate.start ? firstCandidate.start.seconds : 0) + ',"durationSec":' + (firstCandidate.duration ? firstCandidate.duration.seconds : 0) + ',"sequenceId":"' + safeSeqId + '","sequenceName":"' + safeSeqName + '"}';
    } catch (globalErr) {
        return '{"success":false,"error":"Lỗi ES: ' + globalErr.toString().replace(/"/g, "'") + '"}';
    }
}

function refreshTimelineCaption(srtPath) {
    try {
        if (!app.project) return '{"success":false}';
        var isWin = ($.os.indexOf("Windows") !== -1);
        var safeOsPath = isWin ? srtPath.replace(/\//g, "\\") : srtPath.replace(/\\/g, "/");
        var srtFile = new File(safeOsPath);
        if (!srtFile.exists) return '{"success":false}';

        // Tìm ProjectItem của file SRT để kích hoạt refreshMedia
        function findAndRefresh(binItem) {
            if (!binItem) return false;
            if (binItem.getMediaPath && binItem.getMediaPath() === srtFile.fsName) {
                if (typeof binItem.refreshMedia === "function") {
                    binItem.refreshMedia();
                    return true;
                }
            }
            if (binItem.children && typeof binItem.children.numItems === "number") {
                for (var i = 0; i < binItem.children.numItems; i++) {
                    if (findAndRefresh(binItem.children[i])) return true;
                }
            }
            return false;
        }

        var refreshed = findAndRefresh(app.project.rootItem);
        return '{"success":' + (refreshed ? 'true' : 'false') + '}';
    } catch (e) {
        return '{"success":false}';
    }
}

function extractCaptionsFromSequence() {
    try {
        if (!app.project || !app.project.activeSequence) {
            return '{"success":false,"error":"Chưa mở Sequence nào trên Timeline."}';
        }
        var seq = app.project.activeSequence;
        var seqId = seq.sequenceID ? seq.sequenceID.toString() : seq.name;
        var seqName = seq.name;
        var foundSrtPath = null;
        var clipLabel = "";

        try {
            var sel = seq.getSelection();
            var selLen = sel ? (sel.length || sel.numItems || 0) : 0;
            for (var s = 0; s < selLen; s++) {
                var it = sel[s];
                if (it && it.projectItem && it.projectItem.getMediaPath) {
                    var mp = it.projectItem.getMediaPath();
                    if (mp && (mp.toLowerCase().indexOf(".srt") !== -1 || mp.toLowerCase().indexOf(".vtt") !== -1)) {
                        foundSrtPath = mp;
                        clipLabel = it.name || "Selected Subtitle";
                        break;
                    }
                }
            }
        } catch (e1) {}

        if (!foundSrtPath && app.project.rootItem) {
            function searchBinRecursive(binItem) {
                if (!binItem) return null;
                if (binItem.children && typeof binItem.children.numItems === "number") {
                    for (var i = 0; i < binItem.children.numItems; i++) {
                        var childMatch = searchBinRecursive(binItem.children[i]);
                        if (childMatch) return childMatch;
                    }
                }
                if (binItem.getMediaPath) {
                    var p = binItem.getMediaPath();
                    if (p && p.length > 0) {
                        var low = p.toLowerCase();
                        if (low.indexOf(".srt") !== -1 || low.indexOf(".vtt") !== -1) {
                            return { path: p, name: binItem.name };
                        }
                    }
                }
                return null;
            }
            var rootMatch = searchBinRecursive(app.project.rootItem);
            if (rootMatch) {
                foundSrtPath = rootMatch.path;
                clipLabel = rootMatch.name;
            }
        }

        var safeSeqId = seqId.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
        var safeSeqName = seqName.replace(/\\/g, "\\\\").replace(/"/g, '\\"');

        if (foundSrtPath) {
            var safePath = foundSrtPath.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
            var safeName = clipLabel.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
            return '{"success":true,"srtPath":"' + safePath + '","clipName":"' + safeName + '","sequenceId":"' + safeSeqId + '","sequenceName":"' + safeSeqName + '"}';
        }

        return '{"success":false,"error":"Chưa tìm thấy tệp .srt trong Project Panel.","sequenceId":"' + safeSeqId + '","sequenceName":"' + safeSeqName + '"}';
    } catch (scanErr) {
        return '{"success":false,"error":"Lỗi ExtendScript: ' + scanErr.toString().replace(/"/g, "'") + '"}';
    }
}

function importSrtToTimelineCaption(srtPath, insertOffsetSeconds) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Không tìm thấy Sequence đang kích hoạt."}';
        var seq = app.project.activeSequence;
        
        var isWin = ($.os.indexOf("Windows") !== -1);
        var safeOsPath = isWin ? srtPath.replace(/\//g, "\\") : srtPath.replace(/\\/g, "/");
        var srtFile = new File(safeOsPath);

        if (!srtFile.exists) return '{"success":false,"error":"Tệp SRT không tồn tại trên đĩa: ' + safeOsPath.replace(/\\/g, "/") + '"}';

        var uniqueBinName = "Captions_" + new Date().getTime();
        var sandboxBin = app.project.rootItem.createBin(uniqueBinName);

        var importOk = app.project.importFiles([srtFile.fsName], true, sandboxBin, false);

        if (!importOk || !sandboxBin.children || sandboxBin.children.numItems === 0) {
            sandboxBin.deleteBin();
            return '{"success":false,"error":"Premiere không thể đọc tệp phụ đề. Hãy kiểm tra định dạng SRT."}';
        }

        var captionProjectItem = sandboxBin.children[0];
        var insertOffset = (typeof insertOffsetSeconds === "number") ? insertOffsetSeconds : 0.0;
        var created = false;

        if (typeof seq.createCaptionTrack === "function") {
            created = seq.createCaptionTrack(captionProjectItem, insertOffset);
        } else {
            sandboxBin.deleteBin();
            return '{"success":false,"error":"Bản Premiere hiện tại không hỗ trợ hàm createCaptionTrack."}';
        }

        if (typeof captionProjectItem.moveBin === "function") {
            captionProjectItem.moveBin(app.project.rootItem);
        }
        sandboxBin.deleteBin();

        if (created) {
            var safeSrt = srtFile.fsName.replace(/\/g, "\\\\").replace(/"/g, '\\"');
            return '{"success":true,"message":"Đã tạo Caption Track với đầy đủ các khối phụ đề!","srtPath":"' + safeSrt + '"}';
        }

        return '{"success":false,"error":"Không thể gắn Caption Track vào Sequence."}';
    } catch (createErr) {
        return '{"success":false,"error":"Ngoại lệ ExtendScript: ' + createErr.toString().replace(/"/g, "'") + '"}';
    }
}