/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * TimelineBridge Module: Điều phối giao tiếp 2 chiều tốc độ cao giữa CEP Extension và Premiere Pro Timeline.
 */
(function(window) {
    'use strict';

    function TimelineBridge(csInterface) {
        this.cs = csInterface;
        this.knownCuts = {};
        this.isCutInspectorInitialized = false;
        this.lastSeekCallTime = 0;
        this.lastRequestedTimeMs = 0;
        this.pendingSeekTimer = null;
        this.playheadTimer = null;
        this.cutsTimer = null;
        this.reloadHostScript();
    }

    TimelineBridge.prototype.reloadHostScript = function(onDone) {
        if (!this.cs) {
            if (onDone) onDone();
            return;
        }
        var hostPath = '';
        try {
            if (typeof this.cs.getSystemPath === 'function') {
                var extRoot = this.cs.getSystemPath('extension');
                if (extRoot) hostPath = extRoot.split('\\').join('/') + '/host.jsx';
            }
        } catch (eSys) {}
        if (!hostPath && typeof require !== 'undefined') {
            try {
                var path = require('path');
                hostPath = path.join(__dirname, '..', 'host.jsx').split('\\').join('/');
            } catch (eNode) {}
        }
        if (hostPath) {
            this.cs.evalScript('$.evalFile(' + JSON.stringify(hostPath) + ')', function() {
                if (onDone) onDone();
            });
        } else if (onDone) {
            onDone();
        }
    };

    TimelineBridge.prototype.jumpToTimeline = function(timeMs) {
        if (!this.cs) return;
        var self = this;
        var now = Date.now();
        this.lastRequestedTimeMs = Math.max(0, timeMs || 0);

        // Throttle 35ms: Chống flood ExtendScript IPC khi người dùng scrub liên tục
        if (now - this.lastSeekCallTime < 35) {
            if (this.pendingSeekTimer) clearTimeout(this.pendingSeekTimer);
            this.pendingSeekTimer = setTimeout(function() {
                self.lastSeekCallTime = Date.now();
                var secStr = (self.lastRequestedTimeMs / 1000.0).toFixed(3);
                self.cs.evalScript('setTimelinePlayhead(' + secStr + ')');
            }, 35);
            return;
        }

        this.lastSeekCallTime = now;
        var immediateSec = (this.lastRequestedTimeMs / 1000.0).toFixed(3);
        this.cs.evalScript('setTimelinePlayhead(' + immediateSec + ')');
    };

    TimelineBridge.prototype.razorAtSeconds = function(timeSec) {
        if (!this.cs) return;
        this.cs.evalScript('razorTimelineAtSeconds(' + timeSec + ')', function() {});
    };

    TimelineBridge.prototype.getSequenceInOutRange = function(onComplete) {
        if (!this.cs) {
            if (onComplete) onComplete({ hasInOut: false });
            return;
        }
        this.cs.evalScript('getSequenceInOutRange()', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ hasInOut: false });
            }
        });
    };

    TimelineBridge.prototype.getSequenceSettings = function(onComplete) {
        if (!this.cs) {
            if (onComplete) onComplete({ fps: 25, width: 1920, height: 1080 });
            return;
        }
        this.cs.evalScript('getSequenceSettingsInfo()', function(resStr) {
            try {
                var s = JSON.parse(resStr);
                if (onComplete) onComplete(s);
            } catch (e) {
                if (onComplete) onComplete({ fps: 25, width: 1920, height: 1080 });
            }
        });
    };

    TimelineBridge.prototype.updateClipTextDirectly = function(trackIndex, clipIndex, text, trackType, startMs, onComplete) {
        if (!this.cs) return;
        var safeTxt = encodeURIComponent(text);
        var tType = trackType || 'video';
        var sMs = (typeof startMs === 'number' && !isNaN(startMs)) ? Math.round(startMs) : -1;
        this.cs.evalScript('updateTimelineClipText(' + JSON.stringify(tType) + ', ' + trackIndex + ', ' + clipIndex + ', decodeURIComponent("' + safeTxt + '"), ' + sMs + ')', function(resStr) {
            if (onComplete) {
                try {
                    onComplete(JSON.parse(resStr));
                } catch (e) {
                    onComplete({ success: false, raw: resStr });
                }
            }
        });
    };

    TimelineBridge.prototype.updateClipTimingDirectly = function(trackIndex, clipIndex, startMs, endMs, trackType) {
        if (!this.cs) return;
        var sSec = (startMs / 1000.0).toFixed(3);
        var eSec = (endMs / 1000.0).toFixed(3);
        var tType = trackType || 'caption';
        this.cs.evalScript('updateTimelineClipTiming(' + (trackIndex || 0) + ', ' + (clipIndex || 0) + ', ' + sSec + ', ' + eSec + ', ' + JSON.stringify(tType) + ')');
    };

    /*
     * [QUAN TRỌNG]: Thăm dò chuỗi mốc thời gian Native Caption trên Timeline (Chiều A).
     */
    TimelineBridge.prototype.getNativeCaptionFingerprint = function(onComplete) {
        if (!this.cs) { if (onComplete) onComplete(""); return; }
        this.cs.evalScript('getNativeCaptionFingerprint()', function(resStr) {
            if (onComplete) onComplete((resStr || '').trim());
        });
    };

    TimelineBridge.prototype.scanAudioSources = function(onComplete) {
        if (!this.cs) return;
        this.cs.evalScript('scanAudioSources()', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete([]);
            }
        });
    };

    TimelineBridge.prototype.scanVideoTracks = function(onComplete) {
        if (!this.cs) return;
        this.cs.evalScript('scanVideoTracks()', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete([]);
            }
        });
    };

    TimelineBridge.prototype.getClipInfo = function(sourceId, onComplete) {
        if (!this.cs) return;
        this.cs.evalScript('getActiveMediaClipInfo("' + (sourceId || 'selection') + '")', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.extractCaptions = function(targetVideoTrackId, onComplete) {
        if (!this.cs) return;
        var arg = targetVideoTrackId ? '"' + targetVideoTrackId + '"' : '"video_0"';
        this.cs.evalScript('extractCaptionsFromSequence(' + arg + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.importSrtToCaptionTrack = function(srtPath, onComplete) {
        if (!this.cs) return;
        var safePath = srtPath.split('\\').join('/');
        this.cs.evalScript('importSrtToTimelineCaption("' + safePath + '", 0.0)', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.buildFcpXmlForGraphicSubtitles = function(blocks, fps, width, height) {
        fps = fps || 25;
        width = width || 1920;
        height = height || 1080;

        var totalDurFrames = 0;
        if (blocks.length > 0) {
            totalDurFrames = Math.ceil((blocks[blocks.length - 1].endMs / 1000.0) * fps) + fps;
        }

        var xmlLines = [];
        xmlLines.push('<?xml version="1.0" encoding="UTF-8"?>');
        xmlLines.push('<!DOCTYPE xmeml>');
        xmlLines.push('<xmeml version="4">');
        xmlLines.push('  <sequence id="sequence-graphic-captions">');
        xmlLines.push('    <name>Graphic_Subtitles</name>');
        xmlLines.push('    <duration>' + totalDurFrames + '</duration>');
        xmlLines.push('    <rate><timebase>' + fps + '</timebase><ntsc>FALSE</ntsc></rate>');
        xmlLines.push('    <media>');
        xmlLines.push('      <video>');
        xmlLines.push('        <format>');
        xmlLines.push('          <samplecharacteristics>');
        xmlLines.push('            <rate><timebase>' + fps + '</timebase><ntsc>FALSE</ntsc></rate>');
        xmlLines.push('            <width>' + width + '</width>');
        xmlLines.push('            <height>' + height + '</height>');
        xmlLines.push('            <pixelaspectratio>square</pixelaspectratio>');
        xmlLines.push('            <fielddominance>none</fielddominance>');
        xmlLines.push('          </samplecharacteristics>');
        xmlLines.push('        </format>');
        xmlLines.push('        <track>');

        blocks.forEach(function(b, idx) {
            var sFrame = Math.round((b.startMs / 1000.0) * fps);
            var eFrame = Math.max(sFrame + 1, Math.round((b.endMs / 1000.0) * fps));
            var durFrames = eFrame - sFrame;
            var safeText = (b.text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

            xmlLines.push('          <generatoritem id="clipitem_text_' + (idx + 1) + '">');
            xmlLines.push('            <name>' + safeText + '</name>');
            xmlLines.push('            <duration>' + durFrames + '</duration>');
            xmlLines.push('            <rate><timebase>' + fps + '</timebase><ntsc>FALSE</ntsc></rate>');
            xmlLines.push('            <start>' + sFrame + '</start>');
            xmlLines.push('            <end>' + eFrame + '</end>');
            xmlLines.push('            <in>0</in>');
            xmlLines.push('            <out>' + durFrames + '</out>');
            xmlLines.push('            <effect>');
            xmlLines.push('              <name>Text</name>');
            xmlLines.push('              <effectid>Text</effectid>');
            xmlLines.push('              <effecttype>generator</effecttype>');
            xmlLines.push('              <mediatype>video</mediatype>');
            xmlLines.push('              <parameter>');
            xmlLines.push('                <parameterid>str</parameterid>');
            xmlLines.push('                <name>Text</name>');
            xmlLines.push('                <value>' + safeText + '</value>');
            xmlLines.push('              </parameter>');
            xmlLines.push('              <parameter>');
            xmlLines.push('                <parameterid>font</parameterid>');
            xmlLines.push('                <name>Font</name>');
            xmlLines.push('                <value>Arial</value>');
            xmlLines.push('              </parameter>');
            xmlLines.push('              <parameter>');
            xmlLines.push('                <parameterid>size</parameterid>');
            xmlLines.push('                <name>Size</name>');
            xmlLines.push('                <value>48</value>');
            xmlLines.push('              </parameter>');
            xmlLines.push('            </effect>');
            xmlLines.push('          </generatoritem>');
        });

        xmlLines.push('          <enabled>TRUE</enabled>');
        xmlLines.push('          <locked>FALSE</locked>');
        xmlLines.push('        </track>');
        xmlLines.push('      </video>');
        xmlLines.push('    </media>');
        xmlLines.push('  </sequence>');
        xmlLines.push('</xmeml>');

        return xmlLines.join('\r\n');
    };

    TimelineBridge.prototype.importGraphicXml = function(xmlPath, targetVTrackIdx, onComplete) {
        if (!this.cs) return;
        var safePath = xmlPath.split('\\').join('/');
        var tIdx = parseInt(targetVTrackIdx, 10);
        if (isNaN(tIdx) || tIdx < 0) tIdx = 1;
        this.cs.evalScript('importGraphicXmlToSequence("' + safePath + '", ' + tIdx + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.startPolling = function(getTargetVTrackIndex, onPlayheadChange, onTimelineCutDetected, playheadIntervalMs, getSyncWatchConfig, onRealtimeSync) {
        if (!this.cs) return;
        var self = this;
        var isPlayheadBusy = false;

        // Dọn dẹp timer cũ trước khi khởi tạo luồng mới
        if (this.playheadTimer) clearInterval(this.playheadTimer);
        if (this.cutsTimer) { clearInterval(this.cutsTimer); this.cutsTimer = null; }

        // Luồng đồng bộ Playhead & Realtime MOGRT/Media Track với chu kỳ nhẹ nhàng (125ms), tự drop frame nếu Premiere bận
        this.lastObservedSequenceId = "";
        this.lastObservedTimebase = "";

        this.playheadTimer = setInterval(function() {
            if (isPlayheadBusy) return;
            isPlayheadBusy = true;
            var cfg = (typeof getSyncWatchConfig === 'function') ? (getSyncWatchConfig() || {}) : {};
            var mIdx = (cfg.mogrtTrackIdx !== undefined && cfg.mogrtTrackIdx !== null) ? cfg.mogrtTrackIdx : -1;
            var prevFp = cfg.prevMogrtFp || '';
            var aIdx = (cfg.audioTrackIdx !== undefined && cfg.audioTrackIdx !== null) ? cfg.audioTrackIdx : -1;
            var prevCapFp = cfg.prevCapFp || '';
            var expr = 'getTimelineContextSnapshot(' + mIdx + ', ' + JSON.stringify(prevFp) + ', ' + aIdx + ', ' + JSON.stringify(prevCapFp) + ')';

            self.cs.evalScript(expr, function(resStr) {
                isPlayheadBusy = false;
                try {
                    var snap = JSON.parse(resStr);
                    if (!snap || !snap.active) return;

                    if (self.lastObservedSequenceId && (self.lastObservedSequenceId !== snap.sequenceId || self.lastObservedTimebase !== snap.timebase)) {
                        if (self.onSequenceMutated) {
                            self.onSequenceMutated(snap);
                        }
                    }
                    self.lastObservedSequenceId = snap.sequenceId;
                    self.lastObservedTimebase = snap.timebase;

                    var sec = parseFloat(snap.relativeSeconds);
                    if (!isNaN(sec) && sec >= 0 && onPlayheadChange) {
                        onPlayheadChange(Math.round(sec * 1000));
                    }
                    if (onRealtimeSync && (snap.mogrtFp !== undefined || snap.capFp !== undefined || snap.audioFp !== undefined)) {
                        onRealtimeSync(snap);
                    }
                } catch (eSnap) {}
            });
        }, Math.max(120, playheadIntervalMs || 125));
    };

    TimelineBridge.prototype.batchRazorTimeline = function(cutPoints, cutOptions, onComplete) {
        if (!this.cs) return;
        if (typeof cutOptions === 'function') {
            onComplete = cutOptions;
            cutOptions = null;
        }
        var jsonStr = JSON.stringify(cutPoints || []);
        var optStr = JSON.stringify(cutOptions || {});
        this.cs.evalScript('batchRazorTimeline(' + JSON.stringify(jsonStr) + ', ' + JSON.stringify(optStr) + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.removeGapsOutsideCaptions = function(gapRanges, cutOptions, onComplete) {
        if (!this.cs) return;
        if (typeof cutOptions === 'function') {
            onComplete = cutOptions;
            cutOptions = null;
        }
        var jsonGaps = JSON.stringify(gapRanges || []);
        var jsonOpt = JSON.stringify(cutOptions || {});
        this.cs.evalScript('removeTimelineGapsOutsideCaptions(' + JSON.stringify(jsonGaps) + ', ' + JSON.stringify(jsonOpt) + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.applyTrackZoom = function(zoomOptions, onComplete) {
        if (!this.cs) return;
        this.cs.evalScript('applyTrackZoom(' + JSON.stringify(JSON.stringify(zoomOptions)) + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.scanProjectSrtFiles = function(onComplete) {
        if (!this.cs) {
            if (onComplete) onComplete({ success: false, error: 'CEP chưa sẵn sàng', items: [] });
            return;
        }
        this.cs.evalScript('scanProjectSrtFiles()', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr, items: [] });
            }
        });
    };

    TimelineBridge.prototype.getSelectedProjectSrt = function(onComplete) {
        if (!this.cs) {
            if (onComplete) onComplete({ success: false, error: 'CEP chưa sẵn sàng' });
            return;
        }
        this.cs.evalScript('getSelectedProjectSrt()', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.readTextFile = function(filePath, onComplete) {
        if (!filePath) {
            if (onComplete) onComplete({ success: false, error: 'Đường dẫn file rỗng.' });
            return;
        }
        if (typeof require !== 'undefined') {
            try {
                var fs = require('fs');
                var content = fs.readFileSync(filePath, 'utf8');
                if (content && content.charCodeAt(0) === 0xFEFF) {
                    content = content.slice(1);
                }
                if (onComplete) onComplete({ success: true, content: content });
                return;
            } catch (nodeErr) {
                // Fallback sang ExtendScript File.read() nếu Node fs gặp lỗi
            }
        }
        if (!this.cs) {
            if (onComplete) onComplete({ success: false, error: 'Không thể đọc file.' });
            return;
        }
        this.cs.evalScript('readTextFileFromDisk(' + JSON.stringify(filePath) + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.writeTextFile = function(filePath, text, onComplete) {
        if (!filePath) {
            if (onComplete) onComplete({ success: false, error: 'Đường dẫn file rỗng.' });
            return;
        }
        if (typeof require !== 'undefined') {
            try {
                var fs = require('fs');
                fs.writeFileSync(filePath, text, 'utf8');
                if (onComplete) onComplete({ success: true });
                return;
            } catch (nodeErr) {
                // Fallback sang ExtendScript File.write()
            }
        }
        if (!this.cs) {
            if (onComplete) onComplete({ success: false, error: 'Không thể ghi file.' });
            return;
        }
        this.cs.evalScript('writeTextFileToDisk(' + JSON.stringify(filePath) + ', ' + JSON.stringify(encodeURIComponent(text || '')) + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.importMogrtSubtitles = function(mogrtPath, blocks, targetVTrackIdx, clearExisting, onComplete) {
        if (!this.cs) {
            if (onComplete) onComplete({ success: false, error: 'CEP chưa sẵn sàng' });
            return;
        }
        var tIdx = parseInt(targetVTrackIdx, 10);
        if (isNaN(tIdx) || tIdx < 0) tIdx = 1;
        var payload = JSON.stringify((blocks || []).map(function(b) {
            return { startMs: b.startMs, endMs: b.endMs, text: b.text || '' };
        }));
        var expr = 'importMogrtSubtitles(' + JSON.stringify(mogrtPath || '') + ', ' + JSON.stringify(payload) + ', ' + tIdx + ', ' + (clearExisting ? 'true' : 'false') + ')';
        this.cs.evalScript(expr, function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr });
            }
        });
    };

    TimelineBridge.prototype.extractMogrtFromVideoTrack = function(vTrackIdx, onComplete) {
        if (!this.cs) {
            if (onComplete) onComplete({ success: false, error: 'CEP chưa sẵn sàng', blocks: [] });
            return;
        }
        var tIdx = parseInt(vTrackIdx, 10);
        if (isNaN(tIdx) || tIdx < 0) tIdx = 1;
        this.cs.evalScript('extractMogrtFromVideoTrack(' + tIdx + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false, error: resStr, blocks: [] });
            }
        });
    };

    TimelineBridge.prototype.getMogrtTrackFingerprint = function(vTrackIdx, onComplete) {
        if (!this.cs) return;
        var tIdx = parseInt(vTrackIdx, 10);
        if (isNaN(tIdx) || tIdx < 0) tIdx = 1;
        this.cs.evalScript('getMogrtTrackFingerprint(' + tIdx + ')', function(resStr) {
            if (onComplete) onComplete((resStr || '').trim());
        });
    };

    TimelineBridge.prototype.deleteMogrtClip = function(vTrackIdx, clipIndex, onComplete) {
        if (!this.cs) return;
        var tIdx = parseInt(vTrackIdx, 10);
        var cIdx = parseInt(clipIndex, 10);
        this.cs.evalScript('deleteMogrtClip(' + tIdx + ', ' + cIdx + ')', function(resStr) {
            try {
                var res = JSON.parse(resStr);
                if (onComplete) onComplete(res);
            } catch (e) {
                if (onComplete) onComplete({ success: false });
            }
        });
    };

    window.TimelineBridge = TimelineBridge;
})(window);
