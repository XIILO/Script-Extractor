/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/*global $, app, Folder, File, qe, Time*/

function setTimelinePlayhead(seconds) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Chưa mở Sequence."}';
        var seq = app.project.activeSequence;
        var targetSec = parseFloat(seconds);
        if (isNaN(targetSec) || targetSec < 0) targetSec = 0.0;

        // Bù trừ mốc thời gian bắt đầu của Sequence (zeroPoint ticks)
        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}

        var targetTicks = Math.round(targetSec * 254016000000) + baseTicks;
        seq.setPlayerPosition(targetTicks.toString());
        return '{"success":true,"seconds":' + targetSec + '}';
    } catch (e) {
        var errStr = e.toString().split('"').join("'");
        return '{"success":false,"error":"' + errStr + '"}';
    }
}

function getTimelinePlayheadSeconds() {
    try {
        if (!app.project || !app.project.activeSequence) return '-1';
        var seq = app.project.activeSequence;
        var pt = seq.getPlayerPosition();
        if (pt && typeof pt.seconds === "number") {
            var baseTicks = 0;
            try {
                if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
            } catch (zpErr) {}
            var baseSeconds = baseTicks / 254016000000.0;
            var relativeSec = Math.max(0, pt.seconds - baseSeconds);
            return relativeSec.toString();
        }
        return '-1';
    } catch (e) {
        return '-1';
    }
}

/*
 * [SEQUENCE CONTEXT SNAPSHOT ENGINE]:
 * Bóc tách trạng thái toàn diện của Sequence trong 1 lượt IPC duy nhất (Playhead, ID, Timebase, ZeroPoint)
 * cho phép CEP theo dõi biến động Sequence theo thời gian thực mà không gây nghẽn UI.
 */
function getTimelineContextSnapshot(mogrtTrackIdx, prevMogrtFp, audioTrackIdx, prevCapFp) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"active":false}';
        var seq = app.project.activeSequence;
        var pt = seq.getPlayerPosition();
        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSeconds = baseTicks / 254016000000.0;
        var curSec = (pt && typeof pt.seconds === "number") ? pt.seconds : 0.0;
        var relSec = Math.max(0.0, curSec - baseSeconds);
        var seqId = seq.sequenceID ? seq.sequenceID.toString() : seq.name;
        var tb = seq.timebase ? seq.timebase.toString() : "10160640000";

        var extra = "";
        var mIdx = (mogrtTrackIdx !== undefined && mogrtTrackIdx !== null) ? parseInt(mogrtTrackIdx, 10) : -1;
        if (!isNaN(mIdx) && mIdx >= 0 && seq.videoTracks && mIdx < seq.videoTracks.numTracks) {
            var vTrk = seq.videoTracks[mIdx];
            var nVC = (vTrk && vTrk.clips) ? (vTrk.clips.numItems || 0) : 0;
            var mParts = [];
            var mBounds = [];
            for (var vi = 0; vi < nVC; vi++) {
                var vc = vTrk.clips[vi];
                if (!vc || vc.disabled) continue;
                var vs = vc.start ? Math.max(0, Math.round((vc.start.seconds - baseSeconds) * 1000)) : 0;
                var ve = vc.end ? Math.max(vs + 60, Math.round((vc.end.seconds - baseSeconds) * 1000)) : (vs + 1000);
                mParts.push(vs + "_" + ve);
                mBounds.push("[" + vs + "," + ve + "," + vi + "]");
            }
            var mFp = "v" + mIdx + ":" + mBounds.length + "|" + mParts.join(",");
            extra += ',"mogrtFp":"' + mFp + '"';
            if (mFp !== (prevMogrtFp || "")) {
                extra += ',"mogrtBounds":[' + mBounds.join(",") + ']';
            }
        }

        if (seq.captionTracks && seq.captionTracks.numTracks > 0) {
            var cTrk = seq.captionTracks[0];
            var nCC = (cTrk && cTrk.clips) ? (cTrk.clips.numItems || 0) : 0;
            var cParts = [];
            var cBounds = [];
            for (var ci = 0; ci < nCC; ci++) {
                var cc = cTrk.clips[ci];
                if (!cc || cc.disabled) continue;
                var cs = cc.start ? Math.max(0, Math.round((cc.start.seconds - baseSeconds) * 1000)) : 0;
                var ce = cc.end ? Math.max(cs + 60, Math.round((cc.end.seconds - baseSeconds) * 1000)) : (cs + 1000);
                cParts.push(cs + "_" + ce);
                cBounds.push("[" + cs + "," + ce + "," + ci + "]");
            }
            var cFp = "c0:" + cBounds.length + "|" + cParts.join(",");
            extra += ',"capFp":"' + cFp + '"';
            if (cFp !== (prevCapFp || "")) {
                extra += ',"capBounds":[' + cBounds.join(",") + ']';
            }
        }

        var aIdx = (audioTrackIdx !== undefined && audioTrackIdx !== null) ? parseInt(audioTrackIdx, 10) : -1;
        if (!isNaN(aIdx) && aIdx >= 0 && seq.audioTracks && aIdx < seq.audioTracks.numTracks) {
            var aTrk = seq.audioTracks[aIdx];
            var nAC = (aTrk && aTrk.clips) ? (aTrk.clips.numItems || 0) : 0;
            var aParts = [];
            for (var ai = 0; ai < nAC; ai++) {
                var ac = aTrk.clips[ai];
                if (!ac || ac.disabled) continue;
                var as = ac.start ? Math.round((ac.start.seconds - baseSeconds) * 1000) : 0;
                var ad = ac.duration ? Math.round(ac.duration.seconds * 1000) : 0;
                var ain = ac.inPoint ? Math.round(ac.inPoint.seconds * 1000) : 0;
                aParts.push(as + "_" + ad + "_" + ain);
            }
            extra += ',"audioFp":"a' + aIdx + ':' + aParts.length + '|' + aParts.join(",") + '"';
        }

        return '{"active":true,"relativeSeconds":' + relSec.toFixed(3) + ',"sequenceId":"' + seqId.split('"').join("'") + '","timebase":"' + tb + '"' + extra + '}';
    } catch (err) {
        return '{"active":false}';
    }
}

function getSequenceInOutRange() {
    try {
        if (!app.project || !app.project.activeSequence) return '{"hasInOut":false}';
        var seq = app.project.activeSequence;
        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSeconds = baseTicks / 254016000000.0;

        var inSec = -1.0;
        var outSec = -1.0;
        try {
            if (typeof seq.getInPoint === 'function') {
                var rawIn = parseFloat(seq.getInPoint());
                if (!isNaN(rawIn) && rawIn >= 0) inSec = Math.max(0.0, rawIn - baseSeconds);
            }
            if (typeof seq.getOutPoint === 'function') {
                var rawOut = parseFloat(seq.getOutPoint());
                if (!isNaN(rawOut) && rawOut > 0) outSec = Math.max(0.0, rawOut - baseSeconds);
            }
        } catch (eInOut) {}

        if (inSec >= 0 && outSec > inSec && (outSec - inSec) > 0.04) {
            return '{"hasInOut":true,"inMs":' + Math.round(inSec * 1000) + ',"outMs":' + Math.round(outSec * 1000) + '}';
        }
        return '{"hasInOut":false}';
    } catch (e) {
        return '{"hasInOut":false}';
    }
}

function getSequenceSettingsInfo() {
    try {
        if (!app.project || !app.project.activeSequence) {
            return '{"fps":25,"width":1920,"height":1080}';
        }
        var seq = app.project.activeSequence;
        var settings = seq.getSettings ? seq.getSettings() : null;
        var width = (settings && settings.videoFrameWidth) ? settings.videoFrameWidth : 1920;
        var height = (settings && settings.videoFrameHeight) ? settings.videoFrameHeight : 1080;
        var fps = 25;
        try {
            var tb = parseFloat(seq.timebase);
            if (!isNaN(tb) && tb > 0) {
                fps = Math.round(254016000000 / tb);
            }
        } catch (tErr) {}
        if (isNaN(fps) || fps <= 0) fps = 25;
        return '{"fps":' + fps + ',"width":' + width + ',"height":' + height + '}';
    } catch (e) {
        return '{"fps":25,"width":1920,"height":1080}';
    }
}

function isIgnoredMgtPropName(dn) {
    if (!dn) return false;
    var low = String(dn).toLowerCase();
    return (low.indexOf("layername") !== -1 || low.indexOf("ebenenname") !== -1 ||
            low.indexOf("nombre de capa") !== -1 || low.indexOf("nom du calque") !== -1 ||
            low.indexOf("font") !== -1 || low.indexOf("size") !== -1 ||
            low.indexOf("color") !== -1 || low.indexOf("align") !== -1 ||
            low.indexOf("style") !== -1 || low.indexOf("position") !== -1 ||
            low.indexOf("scale") !== -1 || low.indexOf("opacity") !== -1);
}

function isTextProp(prop) {
    if (!prop) return false;
    if (prop.matchName && prop.matchName === "ADBE Text Document") return true;
    var dn = prop.displayName ? String(prop.displayName).toLowerCase() : "";
    if (!dn || isIgnoredMgtPropName(dn)) return false;
    if (dn === "source text" || dn === "text" || dn === "textlayer" ||
        dn === "text layer" || dn === "caption" || dn === "subtitle" || dn === "title") {
        return true;
    }
    if (dn.indexOf("text") !== -1) return true;
    return false;
}

function extractMgtJsonPacket(val) {
    if (!val || typeof val !== "string") return null;
    var bStart = val.indexOf("{");
    var bEnd = val.lastIndexOf("}");
    if (bStart === -1 || bEnd <= bStart) return null;
    try {
        var jsonSlice = val.substring(bStart, bEnd + 1);
        var parsed = JSON.parse(jsonSlice);
        if (!parsed) return null;
        if (typeof parsed.textEditValue === "string") {
            return {
                prefix: val.substring(0, bStart),
                obj: parsed,
                kind: "textEditValue",
                text: parsed.textEditValue
            };
        }
        if (parsed.mTextParam && parsed.mTextParam.mStyleSheet && typeof parsed.mTextParam.mStyleSheet.mText === "string") {
            return {
                prefix: val.substring(0, bStart),
                obj: parsed,
                kind: "mTextParam",
                text: parsed.mTextParam.mStyleSheet.mText
            };
        }
    } catch (eJson) {}
    return null;
}

function buildDefaultMgtTextJson(newText) {
    var txt = String(newText || "");
    return JSON.stringify({
        capPropFontEdit: false,
        capPropFontFauxStyleEdit: false,
        capPropFontSizeEdit: false,
        capPropTextRunCount: 1,
        fontEditValue: "",
        fontFSAllCapsValue: false,
        fontFSBoldValue: false,
        fontFSItalicValue: false,
        fontFSSmallCapsValue: false,
        fontSizeEditValue: 0,
        fontTextRunLength: [txt.length],
        textEditValue: txt
    });
}

function unwrapMgtTextValue(val) {
    if (!val || typeof val !== "string") return "";
    var pkt = extractMgtJsonPacket(val);
    if (pkt) return pkt.text;
    return val;
}

function wrapMgtTextValue(curVal, newText) {
    var pkt = extractMgtJsonPacket(curVal);
    if (pkt && pkt.obj) {
        if (pkt.kind === "textEditValue") {
            pkt.obj.textEditValue = newText;
            if (pkt.obj.fontTextRunLength && pkt.obj.fontTextRunLength instanceof Array) {
                pkt.obj.fontTextRunLength = [newText.length];
            }
            return (pkt.prefix || "") + JSON.stringify(pkt.obj);
        }
        if (pkt.kind === "mTextParam") {
            pkt.obj.mTextParam.mStyleSheet.mText = newText;
            return (pkt.prefix || "") + JSON.stringify(pkt.obj);
        }
    }
    return newText;
}

function isTextEditJsonString(val) {
    return !!extractMgtJsonPacket(val);
}

function isGarbageBinaryText(val) {
    if (!val || typeof val !== "string") return true;
    if (extractMgtJsonPacket(val)) return false;
    if (/[\x00-\x08\x0B\x0C\x0E-\x1F\x7F\uFFFD]/.test(val)) return true;
    var trimmed = val.replace(/^\s+|\s+$/g, "");
    if (!trimmed) return true;
    if (trimmed.length <= 2) {
        var allExtLatin = true;
        for (var i = 0; i < trimmed.length; i++) {
            var code = trimmed.charCodeAt(i);
            if (code < 0x0080 || code > 0x024F) {
                allExtLatin = false;
                break;
            }
        }
        if (allExtLatin) return true;
    }
    return false;
}

function applyTextToProp(prop, curVal, newText) {
    if (!prop || typeof prop.setValue !== "function") return false;
    try {
        if (isTextEditJsonString(curVal)) {
            prop.setValue(wrapMgtTextValue(curVal, newText), 1);
            return true;
        }
        if (isGarbageBinaryText(curVal) && curVal !== "") {
            prop.setValue(buildDefaultMgtTextJson(newText), 1);
            var checkBin = "";
            try { checkBin = prop.getValue(); } catch (eCb) {}
            if (!isTextEditJsonString(checkBin) && checkBin !== newText) {
                try { prop.setValue(newText, 1); } catch (ePlain) {}
            }
            return true;
        }
        prop.setValue(newText, 1);
        var verifyVal = "";
        try { verifyVal = prop.getValue(); } catch (eVer) {}
        if (unwrapMgtTextValue(verifyVal) !== newText) {
            try { prop.setValue(buildDefaultMgtTextJson(newText), 1); } catch (eJsonFallback) {}
        }
        return true;
    } catch (eSet) {
        return false;
    }
}

function getClipText(trackItem, allowNameFallback) {
    if (!trackItem) return "";
    try {
        if (typeof trackItem.getMGTComponent === "function") {
            var mgt = trackItem.getMGTComponent();
            if (mgt && mgt.properties) {
                for (var p = 0; p < mgt.properties.numItems; p++) {
                    var prop = mgt.properties[p];
                    var val = null;
                    try { val = prop ? prop.getValue() : null; } catch (eV1) {}
                    if (val && typeof val === "string" && isTextEditJsonString(val)) {
                        return unwrapMgtTextValue(val);
                    }
                }
                for (var p2 = 0; p2 < mgt.properties.numItems; p2++) {
                    var propB = mgt.properties[p2];
                    var valB = null;
                    try { valB = propB ? propB.getValue() : null; } catch (eV1b) {}
                    if (propB && isTextProp(propB) && valB && typeof valB === "string" && !isGarbageBinaryText(valB)) {
                        return unwrapMgtTextValue(valB);
                    }
                }
                for (var p3 = 0; p3 < mgt.properties.numItems; p3++) {
                    var propC = mgt.properties[p3];
                    if (!propC || isIgnoredMgtPropName(propC.displayName)) continue;
                    var valC = null;
                    try { valC = propC.getValue(); } catch (eV1c) {}
                    if (valC && typeof valC === "string" && !isGarbageBinaryText(valC) && valC.charAt(0) !== "{" && isNaN(Number(valC))) {
                        return valC;
                    }
                }
            }
        }
    } catch (mgtErr) {}

    try {
        if (trackItem.components) {
            for (var c = 0; c < trackItem.components.numItems; c++) {
                var comp = trackItem.components[c];
                if (comp && comp.properties) {
                    for (var cp = 0; cp < comp.properties.numItems; cp++) {
                        var prop2 = comp.properties[cp];
                        var val2 = null;
                        try { val2 = prop2 ? prop2.getValue() : null; } catch (eV2) {}
                        if (val2 && typeof val2 === "string" && isTextEditJsonString(val2)) {
                            return unwrapMgtTextValue(val2);
                        }
                        if (comp.matchName === "AE.ADBE Text" && prop2 && isTextProp(prop2) && val2 && typeof val2 === "string" && !isGarbageBinaryText(val2)) {
                            return unwrapMgtTextValue(val2);
                        }
                    }
                }
            }
        }
    } catch (compErr) {}

    return allowNameFallback ? (trackItem.name || "") : "";
}

function setClipText(trackItem, newText) {
    if (!trackItem) return false;
    var updated = false;
    try {
        if (typeof trackItem.getMGTComponent === "function") {
            var mgt = trackItem.getMGTComponent();
            if (mgt && mgt.properties) {
                for (var p = 0; p < mgt.properties.numItems; p++) {
                    var prop = mgt.properties[p];
                    var curVal = "";
                    try { curVal = prop ? prop.getValue() : ""; } catch (eRv) {}
                    if (isTextEditJsonString(curVal)) {
                        updated = applyTextToProp(prop, curVal, newText);
                        if (updated) break;
                    }
                }
                if (!updated) {
                    for (var p2 = 0; p2 < mgt.properties.numItems; p2++) {
                        var propB = mgt.properties[p2];
                        var curValB = "";
                        try { curValB = propB ? propB.getValue() : ""; } catch (eRvb) {}
                        if (propB && isTextProp(propB)) {
                            updated = applyTextToProp(propB, curValB, newText);
                            if (updated) break;
                        }
                    }
                }
                if (!updated) {
                    for (var p3 = 0; p3 < mgt.properties.numItems; p3++) {
                        var propC = mgt.properties[p3];
                        if (!propC || isIgnoredMgtPropName(propC.displayName)) continue;
                        var curValC = "";
                        try { curValC = propC.getValue(); } catch (eRvc) {}
                        if (typeof curValC === "string" && isNaN(Number(curValC))) {
                            updated = applyTextToProp(propC, curValC, newText);
                            if (updated) break;
                        }
                    }
                }
            }
        }
    } catch (e1) {}

    if (!updated) {
        try {
            if (trackItem.components) {
                for (var c = 0; c < trackItem.components.numItems; c++) {
                    var comp = trackItem.components[c];
                    if (comp && comp.properties) {
                        for (var cp = 0; cp < comp.properties.numItems; cp++) {
                            var prop2 = comp.properties[cp];
                            var curVal2 = "";
                            try { curVal2 = prop2 ? prop2.getValue() : ""; } catch (eRv2) {}
                            if (isTextEditJsonString(curVal2) || (comp.matchName === "AE.ADBE Text" && isTextProp(prop2))) {
                                updated = applyTextToProp(prop2, curVal2, newText);
                                if (updated) break;
                            }
                        }
                    }
                    if (updated) break;
                }
            }
        } catch (e2) {}
    }

    if (updated) {
        try {
            var lbl = (newText || "").replace(/[\r\n]+/g, " ").slice(0, 60);
            if (lbl) trackItem.name = lbl;
        } catch (eLbl) {}
    }
    return updated;
}

/*
 * [QUAN TRỌNG - THIẾT KẾ ĐẶC THÙ PREMIERE 22.6.2]:
 * Bóc tách chuỗi fingerprint siêu nhẹ O(1) gồm các mốc In/Out của toàn bộ clip trên Caption Track.
 * Lý do: Không đọc text văn bản trong chu kỳ thăm dò để triệt tiêu hoàn toàn nguy cơ nghẽn
 * luồng ExtendScript UI của Premiere, cho phép chạy ngầm 1.2s mà không làm rớt FPS khi Playback.
 */
function getNativeCaptionFingerprint() {
    try {
        if (!app.project || !app.project.activeSequence) return "";
        var seq = app.project.activeSequence;
        if (!seq.captionTracks || seq.captionTracks.numTracks === 0) return "";
        var cTrack = seq.captionTracks[0];
        var nClips = (cTrack && cTrack.clips) ? (cTrack.clips.numItems || 0) : 0;
        var parts = ["n:" + nClips];
        for (var i = 0; i < nClips; i++) {
            var c = cTrack.clips[i];
            if (!c || c.disabled) continue;
            var s = c.start ? Math.round(c.start.seconds * 1000) : 0;
            var e = c.end ? Math.round(c.end.seconds * 1000) : 0;
            parts.push(s + "_" + e);
        }
        return parts.join("|");
    } catch (err) {
        return "";
    }
}

function updateTimelineClipText(trackType, trackIndex, clipIndex, newText, startMs) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false}';
        var seq = app.project.activeSequence;
        var tIdx = parseInt(trackIndex, 10) || 0;
        var cIdx = parseInt(clipIndex, 10) || 0;
        var sMs = (startMs !== undefined && startMs !== null) ? parseInt(startMs, 10) : -1;
        var clip = null;

        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSec = baseTicks / 254016000000.0;

        // [QUAN TRỌNG]: Ưu tiên cập nhật trực tiếp vào Native Caption Track của Premiere 22.6.2
        if (trackType !== "video" && seq.captionTracks && tIdx < seq.captionTracks.numTracks) {
            var cTrk = seq.captionTracks[tIdx];
            if (cTrk && cTrk.clips && cIdx < cTrk.clips.numItems) {
                clip = cTrk.clips[cIdx];
            }
        }
        if (!clip && seq.videoTracks && tIdx < seq.videoTracks.numTracks) {
            var vTrk = seq.videoTracks[tIdx];
            var nVC = (vTrk && vTrk.clips) ? (vTrk.clips.numItems || 0) : 0;
            if (cIdx >= 0 && cIdx < nVC) {
                clip = vTrk.clips[cIdx];
            }
            if (!isNaN(sMs) && sMs >= 0 && nVC > 0) {
                var needSearch = !clip;
                if (clip && clip.start) {
                    var clipStartMs = Math.round((clip.start.seconds - baseSec) * 1000);
                    if (Math.abs(clipStartMs - sMs) > 300) needSearch = true;
                }
                if (needSearch) {
                    var bestClip = null;
                    var bestDiff = 600;
                    for (var vi = 0; vi < nVC; vi++) {
                        var cand = vTrk.clips[vi];
                        if (!cand || cand.disabled || !cand.start) continue;
                        var candMs = Math.round((cand.start.seconds - baseSec) * 1000);
                        var diff = Math.abs(candMs - sMs);
                        if (diff < bestDiff) {
                            bestDiff = diff;
                            bestClip = cand;
                        }
                    }
                    if (bestClip) clip = bestClip;
                }
            }
        }
        if (clip) {
            var ok = setClipText(clip, newText);
            return '{"success":' + (ok ? 'true' : 'false') + '}';
        }
        return '{"success":false}';
    } catch (err) {
        return '{"success":false}';
    }
}

/*
 * [QUAN TRỌNG - CHIỀU B: PLUGIN -> TIMELINE]:
 * Cập nhật mốc thời gian In/Out trực tiếp vào Native Caption Track trên Premiere 22.6.2.
 * Cơ chế đổi biên: Đặt clip.end trước nếu kéo dãn sang phải, đặt clip.start trước nếu co sang trái
 * nhằm bảo vệ không bao giờ vi phạm ràng buộc start >= end trong ExtendScript Time API.
 */
function updateTimelineClipTiming(trackIndex, clipIndex, startSeconds, endSeconds, trackType) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false}';
        var seq = app.project.activeSequence;
        var tIdx = parseInt(trackIndex, 10) || 0;
        var cIdx = parseInt(clipIndex, 10) || 0;
        var sSec = parseFloat(startSeconds) || 0.0;
        var eSec = parseFloat(endSeconds) || 0.0;
        var targetClip = null;

        if (trackType !== "video" && seq.captionTracks && tIdx < seq.captionTracks.numTracks) {
            var cTrk = seq.captionTracks[tIdx];
            if (cTrk && cTrk.clips && cIdx < cTrk.clips.numItems) {
                targetClip = cTrk.clips[cIdx];
            }
        }
        if (!targetClip && seq.videoTracks && tIdx < seq.videoTracks.numTracks) {
            var vTrk = seq.videoTracks[tIdx];
            if (vTrk && vTrk.clips && cIdx < vTrk.clips.numItems) {
                targetClip = vTrk.clips[cIdx];
            }
        }

        if (targetClip && typeof Time !== "undefined") {
            var tStart = new Time(); tStart.seconds = sSec;
            var tEnd = new Time(); tEnd.seconds = eSec;
            var curStartSec = targetClip.start ? targetClip.start.seconds : 0.0;
            if (sSec < curStartSec) {
                targetClip.start = tStart;
                targetClip.end = tEnd;
            } else {
                targetClip.end = tEnd;
                targetClip.start = tStart;
            }
            return '{"success":true}';
        }
        return '{"success":false}';
    } catch (e) {
        return '{"success":false}';
    }
}

function razorTimelineAtSeconds(seconds) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Không có Sequence."}';
        var seq = app.project.activeSequence;
        var secNum = parseFloat(seconds) || 0.0;

        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSeconds = baseTicks / 254016000000.0;
        var actualSec = secNum + baseSeconds;

        var fps = 25;
        try {
            var tb = parseFloat(seq.timebase);
            if (!isNaN(tb) && tb > 0) fps = Math.round(254016000000 / tb);
        } catch (tErr) {}
        if (isNaN(fps) || fps <= 0) fps = 25;

        setTimelinePlayhead(secNum);

        // Chuyển đổi sang Timecode chuẩn Sequence để cắt chính xác không phụ thuộc CTI
        var totalFrames = Math.round(actualSec * fps);
        var f = totalFrames % fps;
        var totalSec = Math.floor(totalFrames / fps);
        var s = totalSec % 60;
        var m = Math.floor(totalSec / 60) % 60;
        var h = Math.floor(totalSec / 3600);
        var pad = function(n) { return (n < 10 ? '0' : '') + n; };
        var tcStr = pad(h) + ':' + pad(m) + ':' + pad(s) + ':' + pad(f);

        if (typeof app.enableQE === "function") {
            app.enableQE();
            if (typeof qe !== "undefined" && qe.project && qe.project.getActiveSequence) {
                var qeSeq = qe.project.getActiveSequence();
                if (qeSeq && typeof qeSeq.razor === "function") {
                    try {
                        qeSeq.razor(tcStr);
                        return '{"success":true,"method":"qe_razor_tc"}';
                    } catch (e1) {}
                    try {
                        qeSeq.razor(actualSec);
                        return '{"success":true,"method":"qe_razor_sec"}';
                    } catch (e2) {}
                }
            }
        }

        var cmdId = app.findMenuCommandId("Add Edit");
        if (cmdId && cmdId !== -1) {
            app.executeCommand(cmdId);
            return '{"success":true,"method":"menu_add_edit"}';
        }

        return '{"success":false,"error":"Không thể thực thi lệnh cắt."}';
    } catch (err) {
        var errStr = err.toString().split('"').join("'");
        return '{"success":false,"error":"' + errStr + '"}';
    }
}

function scanAudioSources() {
    try {
        if (!app.project || !app.project.activeSequence) return '[]';
        var seq = app.project.activeSequence;
        var arr = [];

        var aTracks = seq.audioTracks;
        var numAudio = aTracks ? (aTracks.numTracks || 0) : 0;
        for (var i = 0; i < numAudio; i++) {
            var aTrk = aTracks[i];
            var aCount = (aTrk && aTrk.clips) ? (aTrk.clips.numItems || 0) : 0;
            arr.push('{"id":"track_' + i + '","label":"Track A' + (i + 1) + ' (' + aCount + ' clip)"}');
        }
        if (numAudio > 1) {
            arr.push('{"id":"all_audio","label":"Tất cả Track Audio"}');
        }
        return '[' + arr.join(',') + ']';
    } catch (err) {
        return '[]';
    }
}

function scanVideoTracks() {
    try {
        if (!app.project || !app.project.activeSequence) return '[]';
        var seq = app.project.activeSequence;
        var arr = [];
        var vTracks = seq.videoTracks;
        var numV = vTracks ? (vTracks.numTracks || 0) : 0;
        for (var v = 0; v < numV; v++) {
            var vTrk = vTracks[v];
            var vCount = (vTrk && vTrk.clips) ? (vTrk.clips.numItems || 0) : 0;
            arr.push('{"id":"video_' + v + '","label":"Track V' + (v + 1) + ' (' + vCount + ' clips)"}');
        }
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
        var targetTrackIdx = 0;
        if (sourceId && sourceId.indexOf("track_") === 0) {
            targetTrackIdx = parseInt(sourceId.split("_")[1], 10) || 0;
        }

        var aTrks = seq.audioTracks;
        if (sourceId === "all_audio") {
            var numAll = aTrks ? (aTrks.numTracks || 0) : 0;
            for (var at = 0; at < numAll; at++) {
                var trkItem = aTrks[at];
                var nC = (trkItem && trkItem.clips) ? (trkItem.clips.numItems || 0) : 0;
                for (var ci = 0; ci < nC; ci++) {
                    var aItem = trkItem.clips[ci];
                    if (aItem && !aItem.disabled) candidateItems.push(aItem);
                }
            }
        } else {
            if (aTrks && targetTrackIdx >= 0 && targetTrackIdx < aTrks.numTracks) {
                var selATrk = aTrks[targetTrackIdx];
                var nAClips = (selATrk && selATrk.clips) ? (selATrk.clips.numItems || 0) : 0;
                for (var ac = 0; ac < nAClips; ac++) {
                    var aClip = selATrk.clips[ac];
                    if (aClip && !aClip.disabled) candidateItems.push(aClip);
                }
            }
        }

        if (candidateItems.length === 0) {
            return '{"success":false,"error":"Không tìm thấy clip âm thanh nào trên Track đã chọn."}';
        }

        candidateItems.sort(function(a, b) {
            var aStart = (a.start) ? a.start.seconds : 0;
            var bStart = (b.start) ? b.start.seconds : 0;
            return aStart - bStart;
        });

        var uniqueClips = [];
        var mediaPathCache = {};
        for (var k = 0; k < candidateItems.length; k++) {
            var cObj = candidateItems[k];
            var mediaPath = "";
            if (cObj.projectItem) {
                var pId = cObj.projectItem.nodeId || cObj.projectItem.treePath || cObj.name;
                if (mediaPathCache[pId] !== undefined) {
                    mediaPath = mediaPathCache[pId];
                } else if (typeof cObj.projectItem.getMediaPath === "function") {
                    mediaPath = cObj.projectItem.getMediaPath() || "";
                    mediaPathCache[pId] = mediaPath;
                }
            }
            var baseTicks = 0;
            try {
                if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
            } catch (zpErr) {}
            var baseSeconds = baseTicks / 254016000000.0;

            // Trích xuất chuẩn xác tuyệt đối qua cả seconds lẫn ticks và quy chuẩn 0-based
            var sSec = 0.0, dSec = 0.0, inSec = 0.0, outSec = 0.0;
            try {
                if (cObj.start) {
                    var rawStart = (typeof cObj.start.seconds === "number") ? cObj.start.seconds : (parseFloat(cObj.start.ticks) / 254016000000.0);
                    sSec = Math.max(0.0, rawStart - baseSeconds);
                }
                if (cObj.duration) {
                    dSec = (typeof cObj.duration.seconds === "number") ? cObj.duration.seconds : (parseFloat(cObj.duration.ticks) / 254016000000.0);
                }
                if (cObj.inPoint) {
                    inSec = (typeof cObj.inPoint.seconds === "number") ? cObj.inPoint.seconds : (parseFloat(cObj.inPoint.ticks) / 254016000000.0);
                }
                if (cObj.outPoint) {
                    outSec = (typeof cObj.outPoint.seconds === "number") ? cObj.outPoint.seconds : (parseFloat(cObj.outPoint.ticks) / 254016000000.0);
                } else {
                    outSec = inSec + dSec;
                }
            } catch (errCalc) {}
            if (isNaN(sSec) || sSec < 0) sSec = 0.0;
            if (isNaN(dSec) || dSec < 0) dSec = 0.0;
            if (isNaN(inSec) || inSec < 0) inSec = 0.0;
            if (isNaN(outSec) || outSec <= inSec) outSec = inSec + dSec;
            var safePth = mediaPath.split('\\').join('/').split('"').join("'");
            var safeNm = (cObj.name || "Clip").split('"').join("'");
            uniqueClips.push('{"name":"' + safeNm + '","mediaPath":"' + safePth + '","startSec":' + sSec + ',"durationSec":' + dSec + ',"inSec":' + inSec + ',"outSec":' + outSec + '}');
        }

        var seqEndSec = (seq.end && typeof seq.end.seconds === "number") ? seq.end.seconds : 0;
        var seqId = seq.sequenceID ? seq.sequenceID.toString() : seq.name;
        return '{"success":true,"count":' + uniqueClips.length + ',"sequenceDurationSec":' + seqEndSec + ',"clips":[' + uniqueClips.join(',') + '],"sequenceId":"' + seqId.split('"').join("'") + '","sequenceName":"' + seq.name.split('"').join("'") + '"}';
    } catch (globalErr) {
        return '{"success":false,"error":"' + globalErr.toString().split('"').join("'") + '"}';
    }
}

function getTimelineCutPoints(targetVideoTrackIndex) {
    try {
        if (!app.project || !app.project.activeSequence) return '[]';
        var seq = app.project.activeSequence;
        var cuts = [];
        var vTracks = seq.videoTracks;
        var vIdx = parseInt(targetVideoTrackIndex, 10);
        if (isNaN(vIdx) || vIdx < 0 || vIdx >= (vTracks ? vTracks.numTracks : 0)) vIdx = 0;

        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSeconds = baseTicks / 254016000000.0;

        if (vTracks && vTracks[vIdx]) {
            var vTrk = vTracks[vIdx];
            var nVc = (vTrk && vTrk.clips) ? (vTrk.clips.numItems || 0) : 0;
            for (var c = 0; c < nVc; c++) {
                var clip = vTrk.clips[c];
                if (clip && clip.start) {
                    var sSec = (typeof clip.start.seconds === "number") ? clip.start.seconds : (parseFloat(clip.start.ticks) / 254016000000.0);
                    var relSec = Math.max(0.0, sSec - baseSeconds);
                    cuts.push(relSec.toFixed(3));
                }
            }
        }
        return '[' + cuts.join(',') + ']';
    } catch (e) {
        return '[]';
    }
}

function extractCaptionsFromSequence(targetVideoTrackId) {
    try {
        if (!app.project || !app.project.activeSequence) {
            return '{"success":false,"error":"Chưa mở Sequence nào trên Timeline."}';
        }
        var seq = app.project.activeSequence;
        var foundBlocks = [];
        var probeReport = [];

        // TẦNG 1: THỬ NGHIỆM EXTENDSCRIPT RUNTIME (seq.captionTracks)
        try {
            if (seq.captionTracks && typeof seq.captionTracks.numTracks === "number" && seq.captionTracks.numTracks > 0) {
                probeReport.push("seq.captionTracks:" + seq.captionTracks.numTracks);
                for (var ct = 0; ct < seq.captionTracks.numTracks; ct++) {
                    var cTrack = seq.captionTracks[ct];
                    var numC = (cTrack && cTrack.clips) ? (cTrack.clips.numItems || 0) : 0;
                    for (var cc = 0; cc < numC; cc++) {
                        var cItem = cTrack.clips[cc];
                        if (!cItem || cItem.disabled) continue;
                        var sSec1 = cItem.start ? cItem.start.seconds : 0.0;
                        var eSec1 = cItem.end ? cItem.end.seconds : sSec1 + 1.0;
                        var cTxt1 = getClipText(cItem);
                        if (cTxt1) {
                            foundBlocks.push({
                                startMs: Math.round(sSec1 * 1000),
                                endMs: Math.round(eSec1 * 1000),
                                text: cTxt1.trim(),
                                trackIndex: ct,
                                clipIndex: cc
                            });
                        }
                    }
                }
            }
        } catch (eTier1) {
            probeReport.push("T1_Err:" + eTier1.toString().split('"').join("'"));
        }

        // TẦNG 2: THỬ NGHIỆM QE DOM TRÊN PREMIERE PRO 22.6.2
        if (foundBlocks.length === 0) {
            try {
                if (typeof app.enableQE === "function") {
                    app.enableQE();
                    if (typeof qe !== "undefined" && qe.project && qe.project.getActiveSequence) {
                        var qeSeq = qe.project.getActiveSequence();
                        if (qeSeq) {
                            var numQeCaptions = 0;
                            if (typeof qeSeq.numCaptionTracks === "number") {
                                numQeCaptions = qeSeq.numCaptionTracks;
                                probeReport.push("qe.numCaptionTracks:" + numQeCaptions);
                            }
                            if (numQeCaptions > 0 && typeof qeSeq.getCaptionTrackAt === "function") {
                                for (var qci = 0; qci < numQeCaptions; qci++) {
                                    var qTrack = qeSeq.getCaptionTrackAt(qci);
                                    var qCount = (qTrack && typeof qTrack.numItems === "number") ? qTrack.numItems : 0;
                                    probeReport.push("QTrack_" + qci + ":" + qCount + "items");
                                    for (var qi = 0; qi < qCount; qi++) {
                                        var qClip = (typeof qTrack.getItemAt === "function") ? qTrack.getItemAt(qi) : null;
                                        if (qClip) {
                                            var qsSec = (typeof qClip.start === "number") ? qClip.start : ((qClip.start && qClip.start.seconds) ? qClip.start.seconds : 0.0);
                                            var qeSec = (typeof qClip.end === "number") ? qClip.end : ((qClip.end && qClip.end.seconds) ? qClip.end.seconds : qsSec + 1.0);
                                            var qTxt = qClip.name || getClipText(qClip) || "...";
                                            foundBlocks.push({
                                                startMs: Math.round(qsSec * 1000),
                                                endMs: Math.round(qeSec * 1000),
                                                text: qTxt.trim(),
                                                trackIndex: qci,
                                                clipIndex: qi
                                            });
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            } catch (eTier2) {
                probeReport.push("T2_Err:" + eTier2.toString().split('"').join("'"));
            }
        }

        // TẦNG 3: REFLECTION CHẨN ĐOÁN CẤU TRÚC PREMIERE PRO 22.6.2
        var detectedCaptionAPIs = [];
        if (foundBlocks.length === 0) {
            try {
                if (seq.reflect && seq.reflect.properties) {
                    for (var rp = 0; rp < seq.reflect.properties.length; rp++) {
                        var propName = seq.reflect.properties[rp].name;
                        var lowerP = propName.toLowerCase();
                        if (lowerP.indexOf("caption") !== -1 || lowerP.indexOf("sub") !== -1) {
                            detectedCaptionAPIs.push("seq." + propName);
                        }
                    }
                }
                if (typeof qe !== "undefined" && qe.project && qe.project.getActiveSequence) {
                    var qSeqRef = qe.project.getActiveSequence();
                    if (qSeqRef && qSeqRef.reflect) {
                        for (var qp = 0; qp < qSeqRef.reflect.properties.length; qp++) {
                            var qpName = qSeqRef.reflect.properties[qp].name;
                            var qLower = qpName.toLowerCase();
                            if (qLower.indexOf("caption") !== -1 || qLower.indexOf("sub") !== -1) {
                                detectedCaptionAPIs.push("qe." + qpName);
                            }
                        }
                        for (var qm = 0; qm < qSeqRef.reflect.methods.length; qm++) {
                            var qmName = qSeqRef.reflect.methods[qm].name;
                            var qmLower = qmName.toLowerCase();
                            if (qmLower.indexOf("caption") !== -1 || qmLower.indexOf("sub") !== -1) {
                                detectedCaptionAPIs.push("qe." + qmName + "()");
                            }
                        }
                    }
                }
            } catch (refErr) {}
        }

        // ĐÓNG GÓI JSON BẰNG encodeURIComponent (CHỐNG LỖI ESCAPE QUOTE TUYỆT ĐỐI)
        if (foundBlocks.length > 0) {
            foundBlocks.sort(function(a, b) { return a.startMs - b.startMs; });
            var blockJsons = [];
            for (var i = 0; i < foundBlocks.length; i++) {
                var b = foundBlocks[i];
                var encodedTxt = encodeURIComponent(b.text);
                blockJsons.push('{"id":' + (i + 1) + ',"startMs":' + b.startMs + ',"endMs":' + b.endMs + ',"encodedText":"' + encodedTxt + '","trackIndex":' + b.trackIndex + ',"clipIndex":' + b.clipIndex + '}');
            }
            return '{"success":true,"isEncoded":true,"sourceType":"native_caption","blocks":[' + blockJsons.join(',') + '],"probeLog":"' + probeReport.join(';') + '"}';
        }

        return '{"success":false,"error":"Chưa tìm thấy Native Caption block","probeLog":"' + probeReport.join(';') + '","detectedAPIs":"' + detectedCaptionAPIs.join(', ') + '"}';
    } catch (scanErr) {
        var sErr = scanErr.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi trích xuất: ' + sErr + '"}';
    }
}

function importSrtToTimelineCaption(srtPath, insertOffsetSeconds) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Không tìm thấy Sequence đang kích hoạt."}';
        var seq = app.project.activeSequence;
        var isWin = ($.os.indexOf("Windows") !== -1);
        var safeOsPath = isWin ? srtPath.split('/').join('\\') : srtPath.split('\\').join('/');
        var srtFile = new File(safeOsPath);

        if (!srtFile.exists) return '{"success":false,"error":"Tệp SRT không tồn tại trên đĩa."}';

        var uniqueBinName = "Captions_" + new Date().getTime();
        var sandboxBin = app.project.rootItem.createBin(uniqueBinName);
        var importOk = app.project.importFiles([srtFile.fsName], true, sandboxBin, false);

        if (!importOk || !sandboxBin.children || sandboxBin.children.numItems === 0) {
            sandboxBin.deleteBin();
            return '{"success":false,"error":"Premiere không thể đọc tệp phụ đề SRT."}';
        }

        var captionProjectItem = sandboxBin.children[0];
        var insertOffset = (typeof insertOffsetSeconds === "number") ? insertOffsetSeconds : 0.0;
        var created = false;

        if (typeof seq.createCaptionTrack === "function") {
            created = seq.createCaptionTrack(captionProjectItem, insertOffset);
        } else {
            sandboxBin.deleteBin();
            return '{"success":false,"error":"Bản Premiere hiện tại không hỗ trợ createCaptionTrack."}';
        }

        if (typeof captionProjectItem.moveBin === "function") {
            captionProjectItem.moveBin(app.project.rootItem);
        }
        sandboxBin.deleteBin();

        if (created) {
            return '{"success":true,"message":"Đã tạo thành công Native Caption Track trên Timeline!"}';
        }
        return '{"success":false,"error":"Không thể gắn Caption Track vào Sequence."}';
    } catch (err) {
        var errStr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi ES: ' + errStr + '"}';
    }
}

function importGraphicXmlToSequence(xmlPath, targetVTrackIndex) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Chưa mở Sequence nào trên Timeline."}';
        var masterSeq = app.project.activeSequence;
        var isWin = ($.os.indexOf("Windows") !== -1);
        var safeOsPath = isWin ? xmlPath.split('/').join('\\') : xmlPath.split('\\').join('/');
        var xmlFile = new File(safeOsPath);

        if (!xmlFile.exists) return '{"success":false,"error":"Tệp XML không tồn tại."}';

        var binName = "Graphic_Subtitles_" + new Date().getTime();
        var targetBin = app.project.rootItem.createBin(binName);
        var importOk = app.project.importFiles([xmlFile.fsName], true, targetBin, false);

        if (!importOk || !targetBin.children || targetBin.children.numItems === 0) {
            targetBin.deleteBin();
            return '{"success":false,"error":"Premiere không thể đọc file XML kịch bản."}';
        }

        var createdSequenceItem = null;
        for (var i = 0; i < targetBin.children.numItems; i++) {
            var item = targetBin.children[i];
            if (item && item.isSequence && item.isSequence()) {
                createdSequenceItem = item;
                break;
            }
        }
        if (!createdSequenceItem) createdSequenceItem = targetBin.children[0];

        var targetIdx = parseInt(targetVTrackIndex, 10);
        if (isNaN(targetIdx) || targetIdx < 0) targetIdx = 1;
        var vTracks = masterSeq.videoTracks;
        var numV = vTracks ? (vTracks.numTracks || 0) : 0;
        if (targetIdx >= numV) targetIdx = (numV > 1) ? 1 : 0;

        var inserted = false;
        var unpackedCount = 0;
        var vTrack = (vTracks && targetIdx < numV) ? vTracks[targetIdx] : null;

        if (createdSequenceItem && vTrack && typeof vTrack.overwriteClip === "function" && app.project.sequences) {
            try {
                var impSeq = null;
                var nSeq = app.project.sequences.numSequences || 0;
                for (var si = nSeq - 1; si >= 0; si--) {
                    var candSeq = app.project.sequences[si];
                    if (!candSeq || candSeq === masterSeq) continue;
                    if (candSeq.name === createdSequenceItem.name) {
                        impSeq = candSeq;
                        break;
                    }
                }
                if (impSeq && impSeq.videoTracks && impSeq.videoTracks.numTracks > 0) {
                    var impClips = impSeq.videoTracks[0].clips;
                    var impCount = impClips ? (impClips.numItems || 0) : 0;
                    for (var ci = 0; ci < impCount; ci++) {
                        var sc = impClips[ci];
                        if (!sc || !sc.projectItem || !sc.start) continue;
                        var sSec = sc.start.seconds;
                        var eSec = sc.end ? sc.end.seconds : (sSec + 1.0);
                        vTrack.overwriteClip(sc.projectItem, sSec);
                        unpackedCount++;
                        try {
                            var placed = vTrack.clips[vTrack.clips.numItems - 1];
                            if (placed && typeof Time !== "undefined") {
                                var tEnd = new Time();
                                tEnd.seconds = eSec;
                                placed.end = tEnd;
                            }
                            if (placed && sc.name) placed.name = sc.name;
                        } catch (eAdj) {}
                    }
                    if (unpackedCount > 0) inserted = true;
                }
            } catch (eUnpack) {}
        }

        if (!inserted) {
            if (vTrack && typeof vTrack.overwriteClip === "function") {
                vTrack.overwriteClip(createdSequenceItem, 0.0);
                inserted = true;
            } else if (typeof masterSeq.overwriteClip === "function") {
                masterSeq.overwriteClip(createdSequenceItem, 0.0, targetIdx, -1);
                inserted = true;
            }
        }

        var trackLabel = "Track V" + (targetIdx + 1);
        if (inserted) {
            return '{"success":true,"message":"Đã chèn thành công phụ đề Graphic lên ' + trackLabel + '!"}';
        }
        return '{"success":true,"message":"Đã nạp Sequence Graphic vào Project Panel!"}';
    } catch (e) {
        var errStr = e.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi import XML: ' + errStr + '"}';
    }
}

function batchRazorTimeline(cutPointsJson, optionsJson) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Chưa mở Sequence nào."}';
        var seq = app.project.activeSequence;
        var rawCuts = JSON.parse(cutPointsJson);
        if (!rawCuts || rawCuts.length === 0) return '{"success":false,"error":"Danh sách điểm cắt rỗng."}';

        var opt = {};
        try {
            if (optionsJson) opt = JSON.parse(optionsJson);
        } catch (eOpt) {}
        var targetTrackMode = opt.trackMode || 'auto_linked';
        var audioSourceId = opt.audioSource || 'track_0';
        var userTargetVIdx = parseInt(opt.specificVideoTrackIndex, 10) || 0;

        var qeAvailable = false;
        var qeSeq = null;
        try {
            if (typeof app.enableQE === "function") app.enableQE();
            if (typeof qe !== "undefined" && qe && qe.project && qe.project.getActiveSequence) {
                qeSeq = qe.project.getActiveSequence();
                if (qeSeq && typeof qeSeq.razor === "function") qeAvailable = true;
            }
        } catch (qeInitErr) {}

        if (!qeAvailable || !qeSeq) {
            return '{"success":false,"error":"QE DOM không khả dụng trên phiên bản Premiere này."}';
        }

        // Lấy zeroPoint để cộng bù mốc thời gian tuyệt đối của Sequence
        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSeconds = baseTicks / 254016000000.0;

        // [JUST-IN-TIME TICKS QUANTIZATION ENGINE]:
        // Đọc trực tiếp timebase hiện tại của Sequence tại mili-giây bấm cắt. Sai số = 0 ticks.
        var timebaseTicks = 10160640000; // Mặc định 25fps
        try {
            var rawTb = parseFloat(seq.timebase);
            if (!isNaN(rawTb) && rawTb > 0) timebaseTicks = rawTb;
        } catch (tbErr) {}

        var fps = Math.max(1, Math.round(254016000000 / timebaseTicks));

        // Lưu lại vị trí Playhead ban đầu để khôi phục sau khi cắt
        var origPlayerPosTicks = null;
        try {
            var curPos = seq.getPlayerPosition();
            if (curPos && curPos.ticks) origPlayerPosTicks = curPos.ticks.toString();
        } catch (posErr) {}

        var isDropFrame = false;
        try {
            var vDispFmt = seq.videoDisplayFormat;
            if (vDispFmt === 102 || vDispFmt === 106) isDropFrame = true;
        } catch (dfErr) {}

        function formatTimecodeFromTicks(ticksVal, frameTicks) {
            var pad = function(n) { return (n < 10 ? '0' : '') + n; };
            var totalFrameIdx = Math.round(ticksVal / frameTicks);
            var curFps = Math.max(1, Math.round(254016000000 / frameTicks));

            if (isDropFrame && Math.abs(curFps - 30) <= 1) {
                var d = Math.floor(totalFrameIdx / 17982);
                var m = totalFrameIdx % 17982;
                var frameAdj = (m >= 2) ? (d * 18 + 2 * Math.floor((m - 2) / 1798)) : (d * 18);
                var trueF = totalFrameIdx + frameAdj;
                var ff = trueF % 30;
                var ss = Math.floor(trueF / 30) % 60;
                var mm = Math.floor(trueF / 1800) % 60;
                var hh = Math.floor(trueF / 108000);
                return pad(hh) + ';' + pad(mm) + ';' + pad(ss) + ';' + pad(ff);
            }
            var fRem = totalFrameIdx % curFps;
            var totSec = Math.floor(totalFrameIdx / curFps);
            var sSec = totSec % 60;
            var mMin = Math.floor(totSec / 60) % 60;
            var hHour = Math.floor(totSec / 3600);
            return pad(hHour) + ':' + pad(mMin) + ':' + pad(sSec) + ':' + pad(fRem);
        }

        // Sắp xếp các điểm cắt từ LỚN về NHỎ (Descending):
        var validSecs = [];
        for (var c = 0; c < rawCuts.length; c++) {
            var sVal = parseFloat(rawCuts[c]);
            if (!isNaN(sVal) && sVal > 0.04) validSecs.push(sVal);
        }
        validSecs.sort(function(a, b) { return b - a; });

        // Xác định danh sách Audio Track và Video Track cần cắt theo lựa chọn của người dùng
        var targetAudioIndices = [];
        var targetVideoIndices = [];
        var numAudioTracks = (seq.audioTracks && seq.audioTracks.numTracks) ? seq.audioTracks.numTracks : 0;
        var numVideoTracks = (seq.videoTracks && seq.videoTracks.numTracks) ? seq.videoTracks.numTracks : 0;

        var sourceAudioIdx = 0;
        if (audioSourceId && audioSourceId.indexOf('track_') === 0) {
            sourceAudioIdx = parseInt(audioSourceId.split('_')[1], 10) || 0;
        }

        // [SMART LINKED VIDEO RESOLVER]: Quét tìm các Video Track thực sự chứa clip liên kết với Audio
        var detectedVideoTrackMap = {};
        if (targetTrackMode === 'auto_linked') {
            if (sourceAudioIdx < numAudioTracks) {
                var curATrk = seq.audioTracks[sourceAudioIdx];
                var nAC = (curATrk && curATrk.clips) ? (curATrk.clips.numItems || 0) : 0;
                for (var aci = 0; aci < nAC; aci++) {
                    var aClipObj = curATrk.clips[aci];
                    if (!aClipObj || aClipObj.disabled) continue;
                    var aPItem = aClipObj.projectItem;
                    var aStartSec = aClipObj.start ? aClipObj.start.seconds : -1;

                    // Quét toàn bộ Video Tracks để tìm clip có cùng ProjectItem hoặc cùng thời điểm xuất hiện
                    for (var vi = 0; vi < numVideoTracks; vi++) {
                        var vTrkRef = seq.videoTracks[vi];
                        var nVC = (vTrkRef && vTrkRef.clips) ? (vTrkRef.clips.numItems || 0) : 0;
                        for (var vci = 0; vci < nVC; vci++) {
                            var vClipObj = vTrkRef.clips[vci];
                            if (!vClipObj || vClipObj.disabled) continue;
                            var isSameItem = (aPItem && vClipObj.projectItem && aPItem.nodeId && vClipObj.projectItem.nodeId && aPItem.nodeId === vClipObj.projectItem.nodeId);
                            var vStartSec = vClipObj.start ? vClipObj.start.seconds : -2;
                            var isTimeMatch = (Math.abs(vStartSec - aStartSec) < 0.08);

                            if (isSameItem || (isTimeMatch && vClipObj.name === aClipObj.name)) {
                                detectedVideoTrackMap[vi] = true;
                                break;
                            }
                        }
                    }
                }
            }
        }

        if (targetTrackMode === 'source_audio_only') {
            if (audioSourceId === 'all_audio') {
                for (var aAll = 0; aAll < numAudioTracks; aAll++) targetAudioIndices.push(aAll);
            } else if (sourceAudioIdx < numAudioTracks) {
                targetAudioIndices.push(sourceAudioIdx);
            }
        } else if (targetTrackMode === 'specific_video_only') {
            if (userTargetVIdx < numVideoTracks) targetVideoIndices.push(userTargetVIdx);
        } else if (targetTrackMode === 'source_audio_and_specific_video') {
            if (sourceAudioIdx < numAudioTracks) targetAudioIndices.push(sourceAudioIdx);
            if (userTargetVIdx < numVideoTracks) targetVideoIndices.push(userTargetVIdx);
        } else if (targetTrackMode === 'auto_linked') {
            if (sourceAudioIdx < numAudioTracks) targetAudioIndices.push(sourceAudioIdx);
            for (var dVIdx in detectedVideoTrackMap) {
                if (detectedVideoTrackMap.hasOwnProperty(dVIdx)) targetVideoIndices.push(parseInt(dVIdx, 10));
            }
            // Fallback nếu không phát hiện được liên kết: Cắt V1 mặc định
            if (targetVideoIndices.length === 0 && numVideoTracks > 0) {
                targetVideoIndices.push(0);
            }
        } else {
            // Chế độ 'all_tracks': Cắt toàn bộ mọi track trên Timeline
            for (var aX = 0; aX < numAudioTracks; aX++) targetAudioIndices.push(aX);
            for (var vX = 0; vX < numVideoTracks; vX++) targetVideoIndices.push(vX);
        }

        // [TRACK LOCK GUARD - KHIÊN BẢO VỆ CHỐNG CẮT NHẦM]:
        // Ghi nhớ và tạm thời khóa các track KHÔNG thuộc mục tiêu để bảo vệ tuyệt đối
        var origAudioLockStates = [];
        var origVideoLockStates = [];
        var isSpecificTrackMode = (targetTrackMode !== 'all_tracks');

        if (isSpecificTrackMode) {
            for (var aL = 0; aL < numAudioTracks; aL++) {
                var aTrk = seq.audioTracks[aL];
                var aLocked = (aTrk && typeof aTrk.isLocked === 'function') ? aTrk.isLocked() : false;
                origAudioLockStates.push(aLocked);
                var shouldCutAudio = false;
                for (var sa = 0; sa < targetAudioIndices.length; sa++) {
                    if (targetAudioIndices[sa] === aL) { shouldCutAudio = true; break; }
                }
                if (!shouldCutAudio && aTrk && typeof aTrk.setLocked === 'function') {
                    try { aTrk.setLocked(1); } catch (eALock) {}
                }
            }

            for (var vL = 0; vL < numVideoTracks; vL++) {
                var vTrk = seq.videoTracks[vL];
                var vLocked = (vTrk && typeof vTrk.isLocked === 'function') ? vTrk.isLocked() : false;
                origVideoLockStates.push(vLocked);
                var shouldCutVideo = false;
                for (var sv = 0; sv < targetVideoIndices.length; sv++) {
                    if (targetVideoIndices[sv] === vL) { shouldCutVideo = true; break; }
                }
                if (!shouldCutVideo && vTrk && typeof vTrk.setLocked === 'function') {
                    try { vTrk.setLocked(1); } catch (eVLock) {}
                }
            }
        }

        var count = 0;
        var lastErr = "";

        // Quét topology clip hiện hữu thời gian thực trên track nguồn (JIT Realtime Verification)
        var liveClips = [];
        if (sourceAudioIdx < numAudioTracks) {
            var aTrkLive = seq.audioTracks[sourceAudioIdx];
            var nClipsLive = (aTrkLive && aTrkLive.clips) ? (aTrkLive.clips.numItems || 0) : 0;
            for (var cLive = 0; cLive < nClipsLive; cLive++) {
                var itm = aTrkLive.clips[cLive];
                if (itm && !itm.disabled && itm.start && itm.end) {
                    var cStartT = (typeof itm.start.ticks === "string") ? parseFloat(itm.start.ticks) : (itm.start.seconds * 254016000000);
                    var cEndT = (typeof itm.end.ticks === "string") ? parseFloat(itm.end.ticks) : (itm.end.seconds * 254016000000);
                    liveClips.push({ startTicks: cStartT, endTicks: cEndT });
                }
            }
        }

        for (var i = 0; i < validSecs.length; i++) {
            var relSec = validSecs[i];
            var rawAbsoluteTicks = baseTicks + Math.round(relSec * 254016000000);
            // Lượng tử hóa tuyệt đối theo ticks/frame của sequence hiện tại
            var targetTicksExact = Math.round(rawAbsoluteTicks / timebaseTicks) * timebaseTicks;
            var actualTimelineSec = targetTicksExact / 254016000000.0;

            // [REALTIME GAP SHIELD]: Kiểm tra xem mốc cắt có thực sự nằm trong clip đang tồn tại trên timeline không
            if (liveClips.length > 0 && targetTrackMode !== 'all_tracks') {
                var isInsideLiveClip = false;
                var edgeBufferTicks = timebaseTicks * 1.5; // Đệm an toàn 1.5 frames ở 2 đầu mép clip
                for (var clIdx = 0; clIdx < liveClips.length; clIdx++) {
                    var lc = liveClips[clIdx];
                    if (targetTicksExact >= (lc.startTicks + edgeBufferTicks) && targetTicksExact <= (lc.endTicks - edgeBufferTicks)) {
                        isInsideLiveClip = true;
                        break;
                    }
                }
                // Bỏ qua nếu mốc cắt rơi vào khoảng trống (Gap) hoặc mép clip đã bị trim dời
                if (!isInsideLiveClip) continue;
            }

            var tcStr = formatTimecodeFromTicks(targetTicksExact, timebaseTicks);
            var cutDone = false;

            // PHƯƠNG PHÁP 1: Cắt trực tiếp từng Track riêng biệt qua QE Track API
            if (isSpecificTrackMode) {
                var anyTrackCut = false;
                for (var vt = 0; vt < targetVideoIndices.length; vt++) {
                    var qeVTrack = (typeof qeSeq.getVideoTrackAt === 'function') ? qeSeq.getVideoTrackAt(targetVideoIndices[vt]) : null;
                    if (qeVTrack && typeof qeVTrack.razor === 'function') {
                        try { qeVTrack.razor(tcStr); anyTrackCut = true; } catch (eVt) {}
                    }
                }
                for (var at = 0; at < targetAudioIndices.length; at++) {
                    var qeATrack = (typeof qeSeq.getAudioTrackAt === 'function') ? qeSeq.getAudioTrackAt(targetAudioIndices[at]) : null;
                    if (qeATrack && typeof qeATrack.razor === 'function') {
                        try { qeATrack.razor(tcStr); anyTrackCut = true; } catch (eAt) {}
                    }
                }
                if (anyTrackCut) cutDone = true;
            }

            // PHƯƠNG PHÁP 2 (Fallback có Khiên Khóa Bảo Vệ): Gọi Sequence Razor bằng Timecode chuẩn Ticks
            if (!cutDone) {
                try {
                    qeSeq.razor(tcStr);
                    cutDone = true;
                } catch (errTc) {
                    lastErr = errTc.toString();
                }
            }

            // PHƯƠNG PHÁP 3: Cắt bằng actualTimelineSec lượng tử hóa
            if (!cutDone) {
                try {
                    qeSeq.razor(actualTimelineSec);
                    cutDone = true;
                } catch (errSec) {
                    lastErr = errSec.toString();
                }
            }

            // PHƯƠNG PHÁP 4: Cắt bằng Drop-frame timecode delimiter (;)
            if (!cutDone) {
                try {
                    qeSeq.razor(tcStr.replace(/:/g, ';'));
                    cutDone = true;
                } catch (errDf) {
                    lastErr = errDf.toString();
                }
            }

            // PHƯƠNG PHÁP 5: Đặt Playhead bằng ticks chính xác và gọi Add Edit
            if (!cutDone) {
                try {
                    seq.setPlayerPosition(targetTicksExact.toString());
                    var cmdId = app.findMenuCommandId("Add Edit");
                    if (cmdId && cmdId !== -1) {
                        app.executeCommand(cmdId);
                        cutDone = true;
                    }
                } catch (errCmd) {
                    lastErr = errCmd.toString();
                }
            }

            if (cutDone) count++;
        }

        // [HOÀN TRẢ TRẠNG THÁI KHÓA BAN ĐẦU]: Mở lại chính xác các track như trước khi cắt
        if (isSpecificTrackMode) {
            for (var rA = 0; rA < numAudioTracks && rA < origAudioLockStates.length; rA++) {
                var aT = seq.audioTracks[rA];
                if (aT && typeof aT.setLocked === 'function') {
                    try { aT.setLocked(origAudioLockStates[rA] ? 1 : 0); } catch (eRstA) {}
                }
            }
            for (var rV = 0; rV < numVideoTracks && rV < origVideoLockStates.length; rV++) {
                var vT = seq.videoTracks[rV];
                if (vT && typeof vT.setLocked === 'function') {
                    try { vT.setLocked(origVideoLockStates[rV] ? 1 : 0); } catch (eRstV) {}
                }
            }
        }

        // Khôi phục lại Playhead ban đầu để giao diện không bị giật về cuối timeline
        if (origPlayerPosTicks) {
            try { seq.setPlayerPosition(origPlayerPosTicks); } catch (resErr) {}
        }

        if (count > 0) {
            return '{"success":true,"cutCount":' + count + '}';
        }
        var safeErr = lastErr.split('"').join("'");
        return '{"success":false,"error":"Không thể thực hiện nhát cắt (' + safeErr + ')"}';
    } catch (err) {
        var sErr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi batchRazor: ' + sErr + '"}';
    }
}

/*
 * [ENTERPRISE GAP REMOVAL ENGINE]:
 * Bóc tách và xóa sạch các phân đoạn TrackItem nằm ngoài phạm vi Caption.
 * Tự động cắt rọc biên (Razor), sau đó duyệt ngược từ cuối sequence về đầu
 * và thực thi clip.remove(ripple, alignToVideo) chính xác đến từng ticks.
 */
function removeTimelineGapsOutsideCaptions(gapRangesJson, optionsJson) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Chưa mở Sequence nào."}';
        var seq = app.project.activeSequence;
        var rawGaps = JSON.parse(gapRangesJson);
        if (!rawGaps || rawGaps.length === 0) return '{"success":false,"error":"Không có khoảng trống nào để loại bỏ."}';

        var opt = {};
        try {
            if (optionsJson) opt = JSON.parse(optionsJson);
        } catch (eOpt) {}

        var isRipple = (opt.removalAction === 'ripple_delete');
        var targetTrackMode = opt.trackMode || 'auto_linked';
        var audioSourceId = opt.audioSource || 'track_0';
        var userTargetVIdx = parseInt(opt.specificVideoTrackIndex, 10) || 0;

        // BƯỚC 1: Thu thập toàn bộ các mốc cắt (Bao gồm CẢ các ranh giới Rechunk giữa các câu liền kề)
        var cutPointsMap = {};
        var cutPoints = [];

        // 1.1. Thêm các điểm cắt Rechunk từ Frontend gửi sang (nếu có)
        if (opt.preliminaryCuts && opt.preliminaryCuts.length > 0) {
            for (var pc = 0; pc < opt.preliminaryCuts.length; pc++) {
                var pSec = parseFloat(opt.preliminaryCuts[pc]);
                if (!isNaN(pSec) && pSec > 0.04) {
                    var key1 = Math.round(pSec * 1000);
                    if (!cutPointsMap[key1]) { cutPointsMap[key1] = true; cutPoints.push(pSec); }
                }
            }
        }

        // 1.2. Thêm các ranh giới Gap để bảo đảm rìa cắt chính xác tuyệt đối
        for (var g = 0; g < rawGaps.length; g++) {
            var gap = rawGaps[g];
            if (gap.startSec > 0.04) {
                var kS = Math.round(gap.startSec * 1000);
                if (!cutPointsMap[kS]) { cutPointsMap[kS] = true; cutPoints.push(gap.startSec); }
            }
            if (gap.endSec > 0.04) {
                var kE = Math.round(gap.endSec * 1000);
                if (!cutPointsMap[kE]) { cutPointsMap[kE] = true; cutPoints.push(gap.endSec); }
            }
        }

        if (cutPoints.length > 0) {
            batchRazorTimeline(JSON.stringify(cutPoints), optionsJson);
        }

        // BƯỚC 2: Xác định các Audio & Video Tracks mục tiêu cần quét và xóa
        var numAudioTracks = (seq.audioTracks && seq.audioTracks.numTracks) ? seq.audioTracks.numTracks : 0;
        var numVideoTracks = (seq.videoTracks && seq.videoTracks.numTracks) ? seq.videoTracks.numTracks : 0;
        var sourceAudioIdx = 0;
        if (audioSourceId && audioSourceId.indexOf('track_') === 0) {
            sourceAudioIdx = parseInt(audioSourceId.split('_')[1], 10) || 0;
        }

        var targetAudioIndices = [];
        var targetVideoIndices = [];

        if (targetTrackMode === 'source_audio_only') {
            if (audioSourceId === 'all_audio') {
                for (var aA = 0; aA < numAudioTracks; aA++) targetAudioIndices.push(aA);
            } else if (sourceAudioIdx < numAudioTracks) {
                targetAudioIndices.push(sourceAudioIdx);
            }
        } else if (targetTrackMode === 'specific_video_only') {
            if (userTargetVIdx < numVideoTracks) targetVideoIndices.push(userTargetVIdx);
        } else if (targetTrackMode === 'source_audio_and_specific_video') {
            if (sourceAudioIdx < numAudioTracks) targetAudioIndices.push(sourceAudioIdx);
            if (userTargetVIdx < numVideoTracks) targetVideoIndices.push(userTargetVIdx);
        } else if (targetTrackMode === 'auto_linked') {
            if (sourceAudioIdx < numAudioTracks) targetAudioIndices.push(sourceAudioIdx);
            if (userTargetVIdx < numVideoTracks) {
                targetVideoIndices.push(userTargetVIdx);
            } else if (numVideoTracks > 0) {
                targetVideoIndices.push(0);
            }
        } else {
            // all_tracks
            for (var aAll = 0; aAll < numAudioTracks; aAll++) targetAudioIndices.push(aAll);
            for (var vAll = 0; vAll < numVideoTracks; vAll++) targetVideoIndices.push(vAll);
        }

        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSeconds = baseTicks / 254016000000.0;

        var timebaseTicks = 10160640000;
        try {
            var rawTb = parseFloat(seq.timebase);
            if (!isNaN(rawTb) && rawTb > 0) timebaseTicks = rawTb;
        } catch (tbErr) {}
        var frameSecTolerance = (timebaseTicks / 254016000000.0) * 1.5;

        var removedCount = 0;

        function isClipInsideAnyGap(clipStartSec, clipEndSec) {
            for (var i = 0; i < rawGaps.length; i++) {
                var gStart = rawGaps[i].startSec;
                var gEnd = rawGaps[i].endSec;
                if ((clipStartSec >= gStart - frameSecTolerance) && (clipEndSec <= gEnd + frameSecTolerance)) {
                    return true;
                }
            }
            return false;
        }

        // BƯỚC 3: Xử lý Video Tracks - Duyệt ngược từ cuối về đầu (Descending index)
        for (var vi = 0; vi < targetVideoIndices.length; vi++) {
            var vTrackIdx = targetVideoIndices[vi];
            var vTrack = seq.videoTracks[vTrackIdx];
            if (!vTrack || !vTrack.clips) continue;
            var numVClips = vTrack.clips.numItems || 0;
            for (var cV = numVClips - 1; cV >= 0; cV--) {
                var vClip = vTrack.clips[cV];
                if (!vClip || vClip.disabled) continue;
                var vStart = (typeof vClip.start.seconds === 'number') ? vClip.start.seconds : (parseFloat(vClip.start.ticks) / 254016000000.0);
                var vEnd = (typeof vClip.end.seconds === 'number') ? vClip.end.seconds : (parseFloat(vClip.end.ticks) / 254016000000.0);
                var relVStart = Math.max(0.0, vStart - baseSeconds);
                var relVEnd = Math.max(0.0, vEnd - baseSeconds);

                if (isClipInsideAnyGap(relVStart, relVEnd)) {
                    if (typeof vClip.remove === 'function') {
                        vClip.remove(isRipple ? 1 : 0, 1);
                        removedCount++;
                    }
                }
            }
        }

        // BƯỚC 4: Xử lý Audio Tracks - Duyệt ngược từ cuối về đầu (Descending index)
        for (var ai = 0; ai < targetAudioIndices.length; ai++) {
            var aTrackIdx = targetAudioIndices[ai];
            var aTrack = seq.audioTracks[aTrackIdx];
            if (!aTrack || !aTrack.clips) continue;
            var numAClips = aTrack.clips.numItems || 0;
            for (var cA = numAClips - 1; cA >= 0; cA--) {
                var aClip = aTrack.clips[cA];
                if (!aClip || aClip.disabled) continue;
                var aStart = (typeof aClip.start.seconds === 'number') ? aClip.start.seconds : (parseFloat(aClip.start.ticks) / 254016000000.0);
                var aEnd = (typeof aClip.end.seconds === 'number') ? aClip.end.seconds : (parseFloat(aClip.end.ticks) / 254016000000.0);
                var relAStart = Math.max(0.0, aStart - baseSeconds);
                var relAEnd = Math.max(0.0, aEnd - baseSeconds);

                if (isClipInsideAnyGap(relAStart, relAEnd)) {
                    if (typeof aClip.remove === 'function') {
                        aClip.remove(isRipple ? 1 : 0, 1);
                        removedCount++;
                    }
                }
            }
        }

        return '{"success":true,"removedCount":' + removedCount + ',"mode":"' + (isRipple ? 'ripple_delete' : 'lift') + '"}';
    } catch (errGaps) {
        var errStr = errGaps.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi gỡ khoảng trống: ' + errStr + '"}';
    }
}

// Luật zoom chép từ tab Dựng phim (src/services/autoedit/timeline_engine.py) để hai bên cho cùng kết quả.
// "Ngẫu nhiên" ở đó thực chất luân phiên min/max theo clip chẵn/lẻ nên áp lại nhiều lần vẫn ra như cũ.
// state giữ bộ đếm giữa các clip; n là số thứ tự clip, đếm từ 1.
function planZoomStep(n, opt, state) {
    if (opt.freq === "always") return true;
    function nextGap() {
        if (opt.freq === "fixed") return opt.intervalExact;
        return (n % 2 === 0) ? opt.intervalMax : opt.intervalMin;
    }
    if (state.left > 0) {
        state.left--;
        if (state.left <= 0) state.countdown = nextGap();
        return true;
    }
    state.countdown--;
    if (state.countdown > 0) return false;
    if (opt.durMode === "fixed") state.left = opt.durExact;
    else state.left = (n % 3 === 0) ? opt.durMax : opt.durMin;
    state.left--;
    if (state.left <= 0) state.countdown = nextGap();
    return true;
}

function findMotionScaleParam(trackItem) {
    if (!trackItem || !trackItem.components) return null;
    for (var c = 0; c < trackItem.components.numItems; c++) {
        var comp = trackItem.components[c];
        // Tìm theo matchName vì displayName đổi theo ngôn ngữ Premiere; trong Motion, Scale luôn là thuộc tính thứ 2
        if (comp && comp.matchName === "AE.ADBE Motion" && comp.properties && comp.properties.numItems > 1) {
            return comp.properties[1];
        }
    }
    return null;
}

function applyTrackZoom(optionsJson) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false,"error":"Chưa mở Sequence nào."}';
        var seq = app.project.activeSequence;
        var opt = JSON.parse(optionsJson);
        var vIdx = parseInt(opt.trackIndex, 10) || 0;
        var vTrack = seq.videoTracks[vIdx];
        if (!vTrack || !vTrack.clips) return '{"success":false,"error":"Không tìm thấy Track V' + (vIdx + 1) + '."}';

        var targets = [];
        for (var c = 0; c < vTrack.clips.numItems; c++) {
            var clip = vTrack.clips[c];
            if (!clip) continue;
            if (opt.onlySelected && !clip.isSelected()) continue;
            targets.push(clip);
        }
        if (targets.length === 0) {
            return '{"success":false,"error":"' + (opt.onlySelected ? 'Không có clip nào đang chọn trên Track V' + (vIdx + 1) : 'Track V' + (vIdx + 1) + ' không có clip nào') + '."}';
        }

        var state = { countdown: (opt.freq === "fixed") ? opt.intervalExact : opt.intervalMin, left: 0 };
        var applied = 0, keyframed = 0, noMotion = 0;
        for (var i = 0; i < targets.length; i++) {
            var scale = planZoomStep(i + 1, opt, state) ? opt.max : opt.min;
            var param = findMotionScaleParam(targets[i]);
            if (!param) { noMotion++; continue; }
            // Scale đã có keyframe thì setValue không có tác dụng; bỏ qua để không xoá keyframe người dùng tự đặt
            if (param.isTimeVarying()) { keyframed++; continue; }
            param.setValue(scale, (i === targets.length - 1) ? 1 : 0);
            applied++;
        }
        return '{"success":true,"applied":' + applied + ',"keyframed":' + keyframed + ',"noMotion":' + noMotion + '}';
    } catch (errZoom) {
        var errStr = errZoom.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi zoom: ' + errStr + '"}';
    }
}

/*
 * ============================================================================
 * DIRECT SRT IMPORT / PROJECT MEDIA POOL SCANNER (ES3 STRICT)
 * ============================================================================
 */
function isSrtPath(p) {
    if (!p || typeof p !== 'string') return false;
    var trimmed = p.replace(/^\s+|\s+$/g, '');
    if (trimmed.length < 4) return false;
    return trimmed.slice(-4).toLowerCase() === '.srt';
}

function scanProjectSrtFiles() {
    try {
        if (!app.project || !app.project.rootItem) {
            return '{"success":false,"error":"Chưa mở Project nào.","items":[]}';
        }
        var results = [];
        var seen = {};

        function walkItem(item, binPath) {
            if (!item) return;
            var mediaPath = '';
            if (typeof item.getMediaPath === 'function') {
                try { mediaPath = item.getMediaPath() || ''; } catch (eMp) { mediaPath = ''; }
            }
            if (mediaPath && isSrtPath(mediaPath)) {
                var normKey = mediaPath.toLowerCase().split('\\').join('/');
                if (!seen[normKey]) {
                    seen[normKey] = true;
                    results.push({
                        name: item.name || mediaPath.split(/[\\\/]/).pop(),
                        path: mediaPath,
                        binPath: binPath || ''
                    });
                }
            }
            if (item.children && item.children.numItems > 0) {
                var nextBin = binPath ? (binPath + '/' + (item.name || '')) : (item.name || '');
                for (var i = 0; i < item.children.numItems; i++) {
                    walkItem(item.children[i], nextBin);
                }
            }
        }

        var root = app.project.rootItem;
        if (root.children && root.children.numItems > 0) {
            for (var r = 0; r < root.children.numItems; r++) {
                walkItem(root.children[r], '');
            }
        }
        return JSON.stringify({ success: true, items: results });
    } catch (err) {
        var sErr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi quét Project SRT: ' + sErr + '","items":[]}';
    }
}

function getSelectedProjectSrt() {
    try {
        if (!app.project) {
            return '{"success":false,"error":"Chưa mở Project nào."}';
        }
        if (typeof app.getCurrentProjectViewSelection !== 'function') {
            return '{"success":false,"error":"Phiên bản Premiere không hỗ trợ getCurrentProjectViewSelection."}';
        }
        var sel = app.getCurrentProjectViewSelection();
        if (!sel || sel.length === 0) {
            return '{"success":false,"error":"Không có mục nào đang được chọn trong Project Panel."}';
        }
        for (var i = 0; i < sel.length; i++) {
            var item = sel[i];
            if (!item || typeof item.getMediaPath !== 'function') continue;
            var mediaPath = '';
            try { mediaPath = item.getMediaPath() || ''; } catch (eP) { mediaPath = ''; }
            if (mediaPath && isSrtPath(mediaPath)) {
                return JSON.stringify({
                    success: true,
                    name: item.name || mediaPath.split(/[\\\/]/).pop(),
                    path: mediaPath
                });
            }
        }
        return '{"success":false,"error":"Không thấy file .SRT nào đang được chọn trong Project Panel."}';
    } catch (err) {
        var sErr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi lấy SRT đang chọn: ' + sErr + '"}';
    }
}

function readTextFileFromDisk(filePath) {
    try {
        if (!filePath) return '{"success":false,"error":"Đường dẫn file rỗng."}';
        var f = new File(filePath);
        if (!f.exists) {
            return '{"success":false,"error":"Không tìm thấy file trên ổ đĩa."}';
        }
        f.encoding = "UTF-8";
        if (!f.open("r")) {
            return '{"success":false,"error":"Không thể mở file để đọc."}';
        }
        var content = f.read();
        f.close();
        if (content && content.charCodeAt(0) === 0xFEFF) {
            content = content.slice(1);
        }
        return JSON.stringify({ success: true, content: content });
    } catch (err) {
        var sErr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi đọc file: ' + sErr + '"}';
    }
}

function writeTextFileToDisk(filePath, encodedContent) {
    try {
        if (!filePath) return '{"success":false,"error":"Đường dẫn file rỗng."}';
        var text = decodeURIComponent(encodedContent || '');
        var f = new File(filePath);
        f.encoding = "UTF-8";
        if (!f.open("w")) {
            return '{"success":false,"error":"Không thể mở file để ghi."}';
        }
        f.write(text);
        f.close();
        return '{"success":true}';
    } catch (err) {
        var sErr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi ghi file: ' + sErr + '"}';
    }
}

/*
 * ============================================================================
 * MOGRT VIDEO TRACK ENGINE (PRIMARY 2-WAY LIVE SYNC, ES3 STRICT)
 * ============================================================================
 */
function importMogrtSubtitles(mogrtPath, blocksJson, targetVTrackIdx, clearExisting) {
    try {
        if (!app.project || !app.project.activeSequence) {
            return '{"success":false,"error":"Chưa mở Sequence nào."}';
        }
        if (!mogrtPath) {
            return '{"success":false,"error":"Chưa chọn file .mogrt."}';
        }
        var mFile = new File(mogrtPath);
        if (!mFile.exists) {
            return '{"success":false,"error":"Không tìm thấy file .mogrt trên ổ đĩa."}';
        }
        var seq = app.project.activeSequence;
        if (typeof seq.importMGT !== "function") {
            return '{"success":false,"error":"Phiên bản Premiere không hỗ trợ seq.importMGT."}';
        }

        var blocks = JSON.parse(blocksJson);
        if (!blocks || blocks.length === 0) {
            return '{"success":false,"error":"Kịch bản trống."}';
        }

        var vIdx = parseInt(targetVTrackIdx, 10);
        if (isNaN(vIdx) || vIdx < 0) vIdx = 1;
        if (!seq.videoTracks || vIdx >= seq.videoTracks.numTracks) {
            vIdx = seq.videoTracks ? Math.max(0, seq.videoTracks.numTracks - 1) : 0;
        }

        var vTrk = seq.videoTracks[vIdx];
        if (clearExisting && vTrk && vTrk.clips && vTrk.clips.numItems > 0) {
            for (var rm = vTrk.clips.numItems - 1; rm >= 0; rm--) {
                try {
                    vTrk.clips[rm].remove(false, false);
                } catch (eRm) {}
            }
        }

        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSec = baseTicks / 254016000000.0;

        var created = 0;
        for (var i = 0; i < blocks.length; i++) {
            var b = blocks[i];
            var sSec = (b.startMs || 0) / 1000.0;
            var eSec = Math.max(sSec + 0.08, (b.endMs || 0) / 1000.0);
            var startTicks = Math.round(baseTicks + sSec * 254016000000.0);
            var item = seq.importMGT(mFile.fsName, startTicks.toString(), vIdx, 0);
            if (item) {
                if (typeof Time !== "undefined") {
                    var tEnd = new Time();
                    tEnd.seconds = baseSec + eSec;
                    try { item.end = tEnd; } catch (eEnd) {}
                }
                setClipText(item, b.text || "");
                try {
                    var lbl = (b.text || "").replace(/[\r\n]+/g, " ").slice(0, 60);
                    if (lbl) item.name = lbl;
                } catch (eN) {}
                created++;
            }
        }

        if (created === 0) {
            return '{"success":false,"error":"importMGT không tạo được clip nào (kiểm tra file .mogrt hoặc Video Track)."}';
        }
        return '{"success":true,"count":' + created + ',"trackIndex":' + vIdx + '}';
    } catch (err) {
        var sErr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi importMogrtSubtitles: ' + sErr + '"}';
    }
}

function extractMogrtFromVideoTrack(vTrackIdx) {
    try {
        if (!app.project || !app.project.activeSequence) {
            return '{"success":false,"error":"Chưa mở Sequence nào."}';
        }
        var seq = app.project.activeSequence;
        var vIdx = parseInt(vTrackIdx, 10);
        if (isNaN(vIdx) || vIdx < 0) vIdx = 1;
        if (!seq.videoTracks || vIdx >= seq.videoTracks.numTracks) {
            return '{"success":false,"error":"Không tìm thấy Track V' + (vIdx + 1) + '."}';
        }
        var vTrk = seq.videoTracks[vIdx];
        var nClips = (vTrk && vTrk.clips) ? (vTrk.clips.numItems || 0) : 0;
        var baseTicks = 0;
        try {
            if (seq.zeroPoint) baseTicks = parseFloat(seq.zeroPoint) || 0;
        } catch (zpErr) {}
        var baseSec = baseTicks / 254016000000.0;

        var out = [];
        for (var i = 0; i < nClips; i++) {
            var clip = vTrk.clips[i];
            if (!clip || clip.disabled) continue;
            var txt = getClipText(clip, true);
            if (!txt || !txt.replace(/^\s+|\s+$/g, '')) continue;
            var sSec = clip.start ? Math.max(0.0, clip.start.seconds - baseSec) : 0.0;
            var eSec = clip.end ? Math.max(sSec + 0.08, clip.end.seconds - baseSec) : (sSec + 1.0);
            out.push({
                startMs: Math.round(sSec * 1000),
                endMs: Math.round(eSec * 1000),
                encodedText: encodeURIComponent(txt.replace(/^\s+|\s+$/g, '')),
                trackIndex: vIdx,
                clipIndex: i,
                trackType: "video"
            });
        }
        return JSON.stringify({ success: true, isEncoded: true, trackIndex: vIdx, blocks: out });
    } catch (err) {
        var sErr = err.toString().split('"').join("'");
        return '{"success":false,"error":"Lỗi extractMogrtFromVideoTrack: ' + sErr + '"}';
    }
}

function getMogrtTrackFingerprint(vTrackIdx) {
    try {
        if (!app.project || !app.project.activeSequence) return "";
        var seq = app.project.activeSequence;
        var vIdx = parseInt(vTrackIdx, 10);
        if (isNaN(vIdx) || vIdx < 0) vIdx = 1;
        if (!seq.videoTracks || vIdx >= seq.videoTracks.numTracks) return "";
        var vTrk = seq.videoTracks[vIdx];
        var nClips = (vTrk && vTrk.clips) ? (vTrk.clips.numItems || 0) : 0;
        var parts = ["v" + vIdx + ":" + nClips];
        for (var i = 0; i < nClips; i++) {
            var c = vTrk.clips[i];
            if (!c || c.disabled) continue;
            var s = c.start ? Math.round(c.start.seconds * 1000) : 0;
            var e = c.end ? Math.round(c.end.seconds * 1000) : 0;
            var txt = getClipText(c) || "";
            var h = 0;
            for (var k = 0; k < txt.length; k++) {
                h = ((h * 31) + txt.charCodeAt(k)) & 0x7fffffff;
            }
            parts.push(s + "_" + e + "_" + txt.length + "_" + h);
        }
        return parts.join("|");
    } catch (err) {
        return "";
    }
}

function deleteMogrtClip(vTrackIdx, clipIndex) {
    try {
        if (!app.project || !app.project.activeSequence) return '{"success":false}';
        var seq = app.project.activeSequence;
        var vIdx = parseInt(vTrackIdx, 10);
        var cIdx = parseInt(clipIndex, 10);
        if (isNaN(vIdx) || isNaN(cIdx) || !seq.videoTracks || vIdx < 0 || vIdx >= seq.videoTracks.numTracks) {
            return '{"success":false}';
        }
        var vTrk = seq.videoTracks[vIdx];
        if (!vTrk || !vTrk.clips || cIdx < 0 || cIdx >= vTrk.clips.numItems) {
            return '{"success":false}';
        }
        vTrk.clips[cIdx].remove(false, false);
        return '{"success":true}';
    } catch (err) {
        return '{"success":false}';
    }
}
