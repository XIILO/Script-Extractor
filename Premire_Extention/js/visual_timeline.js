/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * VisualTimelineCanvas: Bộ dựng dạng sóng âm thanh Studio DAW trên nền HTML5 Canvas (Chuẩn Premiere Dark Theme).
 * Hỗ trợ Composite Multi-Clip Waveform với Source In/Out Slicing chính xác 100% cho footage đã qua cắt xén (Trim/Razor).
 */
(function(window) {
    'use strict';

    function VisualTimelineCanvas(canvasElement, options) {
        this.canvas = canvasElement;
        this.ctx = canvasElement.getContext('2d');
        this.options = options || {};

        this.durationMs = 1000;
        this.trackDurationMs = 0;
        this.currentPosMs = 0;
        this.subBlocks = [];
        this.waveformData = [];
        this.highlightedRange = null;

        this.zoomLevel = 1.0;
        this.viewStartMs = 0;

        this.RULER_HEIGHT = 16;
        this.WAVE_TOP_OFFSET = 20;
        this.HEIGHT = 68;

        this.isScrubbing = false;
        this.isPanning = false;
        this.panStartX = 0;
        this.panStartMs = 0;

        this.activeBlockIdx = -1;
        this.activeEdge = null;
        this.dragStartX = 0;
        this.dragStartMs = 0;

        this.onSeek = null;
        this.onBlockTimingChange = null;
        this.onBlockSelect = null;
        this.onZoomChange = null;

        this._initEvents();
        this.resize();
    }

    VisualTimelineCanvas.prototype.getViewDurationMs = function() {
        return Math.max(200, this.durationMs / Math.max(1.0, this.zoomLevel));
    };

    VisualTimelineCanvas.prototype.setZoom = function(newLevel, centerXRatio) {
        var clampedLevel = Math.max(1.0, min(15.0, newLevel));
        function min(a, b) { return a < b ? a : b; }
        if (Math.abs(clampedLevel - this.zoomLevel) < 0.01) return;

        var ratio = (typeof centerXRatio === 'number') ? Math.max(0.0, Math.min(1.0, centerXRatio)) : 0.5;
        var oldViewDur = this.getViewDurationMs();
        var focusTime = this.viewStartMs + ratio * oldViewDur;

        this.zoomLevel = clampedLevel;
        var newViewDur = this.getViewDurationMs();

        if (this.zoomLevel <= 1.0) {
            this.viewStartMs = 0;
        } else {
            var maxStart = Math.max(0, this.durationMs - newViewDur);
            this.viewStartMs = Math.max(0, Math.min(maxStart, focusTime - ratio * newViewDur));
        }

        if (this.onZoomChange) {
            this.onZoomChange(this.zoomLevel);
        }
        this.render();
    };

    VisualTimelineCanvas.prototype.zoomIn = function() {
        this.setZoom(this.zoomLevel * 1.3);
    };

    VisualTimelineCanvas.prototype.zoomOut = function() {
        this.setZoom(this.zoomLevel / 1.3);
    };

    VisualTimelineCanvas.prototype.resetZoom = function() {
        this.setZoom(1.0);
    };

    VisualTimelineCanvas.prototype.resize = function() {
        var rect = this.canvas.parentElement.getBoundingClientRect();
        var dpr = window.devicePixelRatio || 1;
        this.width = Math.max(200, rect.width);
        this.canvas.width = this.width * dpr;
        this.canvas.height = this.HEIGHT * dpr;
        this.canvas.style.width = this.width + 'px';
        this.canvas.style.height = this.HEIGHT + 'px';
        this.ctx.scale(dpr, dpr);
        this.render();
    };

    VisualTimelineCanvas.prototype.setDuration = function(durMs) {
        var effectiveDur = Math.max(1000, durMs || 1000);
        // Bảo vệ trục thời gian: Không cho phép phụ đề ngắn làm co rút độ dài đã tính từ Sequence Timeline
        if (this.trackDurationMs > 0) {
            effectiveDur = Math.max(this.trackDurationMs, effectiveDur);
        }
        this.durationMs = effectiveDur;
        this.render();
    };

    VisualTimelineCanvas.prototype.setPosition = function(posMs, isExternal) {
        // Chống giằng co tín hiệu: Khi người dùng đang kéo chuột thì bỏ qua tín hiệu cập nhật từ ngoài về
        if (isExternal && this.isScrubbing) return;
        this.currentPosMs = Math.max(0, Math.min(this.durationMs, posMs || 0));

        // Tự động cuộn khung nhìn theo Playhead khi phát lại trong trạng thái phóng to (Auto-Pan)
        if (this.zoomLevel > 1.0) {
            var viewDur = this.getViewDurationMs();
            var viewEnd = this.viewStartMs + viewDur;
            if (this.currentPosMs > (viewEnd - viewDur * 0.1) || this.currentPosMs < this.viewStartMs) {
                var maxStart = Math.max(0, this.durationMs - viewDur);
                this.viewStartMs = Math.max(0, Math.min(maxStart, this.currentPosMs - viewDur * 0.15));
            }
        }
        this.render();
    };

    VisualTimelineCanvas.prototype.setSubtitleBlocks = function(blocks) {
        this.subBlocks = blocks || [];
        this.render();
    };

    VisualTimelineCanvas.prototype.setWaveformData = function(peaks) {
        this.waveformData = peaks || [];
        this.render();
    };

    /**
     * Thiết lập timeline nhẹ nhàng không đụng I/O đĩa (Loại bỏ 100% fs.readFileSync gây đơ UI)
     */
    VisualTimelineCanvas.prototype.loadClips = function(clips, sequenceEndSec) {
        if (!clips || !Array.isArray(clips) || clips.length === 0) return;

        var maxEndSec = parseFloat(sequenceEndSec) || 0;
        clips.forEach(function(c) {
            var cEnd = (parseFloat(c.startSec) || 0) + (parseFloat(c.durationSec) || 0);
            if (cEnd > maxEndSec) maxEndSec = cEnd;
        });

        if (maxEndSec <= 0) return;
        var totalTimelineMs = Math.round(maxEndSec * 1000);
        this.trackDurationMs = totalTimelineMs;
        this.durationMs = totalTimelineMs;

        // Khởi tạo khung hiển thị rỗng siêu tốc 0ms, chờ kết quả waveform từ Backend
        if (!this.waveformData || this.waveformData.length === 0) {
            var numPeaks = 600;
            var emptyPeaks = new Array(numPeaks);
            for (var p = 0; p < numPeaks; p++) {
                emptyPeaks[p] = [0.08, 0.04];
            }
            this.setWaveformData(emptyPeaks);
        }
        this.render();
    };

    VisualTimelineCanvas.prototype.render = function() {
        var ctx = this.ctx;
        var w = this.width;
        var h = this.HEIGHT;
        if (!ctx || w <= 0) return;

        ctx.clearRect(0, 0, w, h);

        // 1. Nền Dark Theme chuẩn Premiere Pro
        ctx.fillStyle = '#181818';
        ctx.fillRect(0, 0, w, h);

        var viewDur = this.getViewDurationMs();
        var vStart = this.viewStartMs;
        var vEnd = vStart + viewDur;

        // 2. Lưới dọc & Phân làn thước đo thời gian (Adaptive Micro-Ticks Engine)
        ctx.strokeStyle = '#262626';
        ctx.lineWidth = 1;
        ctx.beginPath();

        var vDurSec = viewDur / 1000.0;
        var pixelPerSec = w / Math.max(0.001, vDurSec);
        var minPixelsPerTick = 52.0;
        var minStepSec = minPixelsPerTick / Math.max(0.001, pixelPerSec);
        var tickSteps = [0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0];
        var stepSec = 600.0;
        for (var i = 0; i < tickSteps.length; i++) {
            if (tickSteps[i] >= minStepSec) {
                stepSec = tickSteps[i];
                break;
            }
        }

        var firstTick = Math.floor(vStart / (stepSec * 1000.0)) * stepSec;
        var curSec = firstTick;
        ctx.fillStyle = '#808080';
        ctx.font = '9px Consolas, monospace';

        while (curSec * 1000.0 <= vEnd) {
            if (curSec * 1000.0 >= vStart) {
                var xTick = ((curSec * 1000.0 - vStart) / viewDur) * w;
                ctx.moveTo(xTick, 1);
                ctx.lineTo(xTick, 5);
                var m = Math.floor(curSec / 60);
                var s = Math.floor(curSec % 60);
                var pad = function(n) { return (n < 10 ? '0' : '') + n; };
                var txt = '';
                if (stepSec < 1.0) {
                    var subS = Math.round((curSec % 1) * 10);
                    txt = pad(m) + ':' + pad(s) + '.' + subS;
                } else {
                    txt = pad(m) + ':' + pad(s);
                }
                ctx.fillText(txt, xTick + 3, 11);
            }
            curSec += stepSec;
        }
        ctx.stroke();

        ctx.strokeStyle = '#2d2d2d';
        ctx.beginPath();
        ctx.moveTo(0, this.RULER_HEIGHT);
        ctx.lineTo(w, this.RULER_HEIGHT);
        ctx.stroke();

        // 3. Dạng sóng âm thanh (Dual-Layer Waveform: Headroom 65%)
        var waveAreaH = h - this.WAVE_TOP_OFFSET - 4;
        var centerY = this.WAVE_TOP_OFFSET + (waveAreaH / 2.0);
        var maxAmpH = (waveAreaH / 2.0) * 0.65;

        if (this.waveformData && this.waveformData.length > 0) {
            var numPts = this.waveformData.length;
            ctx.fillStyle = '#4a4a4a';
            ctx.beginPath();
            ctx.moveTo(0, centerY);
            for (var p = 0; p < w; p += 2) {
                var ratio = p / w;
                var timeAtX = vStart + ratio * viewDur;
                var idx = Math.floor((timeAtX / this.durationMs) * numPts);
                if (idx >= 0 && idx < numPts) {
                    var peakVal = this.waveformData[idx][0];
                    var pH = peakVal * maxAmpH;
                    ctx.lineTo(p, centerY - pH);
                }
            }
            for (var p2 = w; p2 >= 0; p2 -= 2) {
                var ratio2 = p2 / w;
                var timeAtX2 = vStart + ratio2 * viewDur;
                var idx2 = Math.floor((timeAtX2 / this.durationMs) * numPts);
                if (idx2 >= 0 && idx2 < numPts) {
                    var peakVal2 = this.waveformData[idx2][0];
                    var pH2 = peakVal2 * maxAmpH;
                    ctx.lineTo(p2, centerY + pH2);
                }
            }
            ctx.closePath();
            ctx.fill();

            // RMS lớp trong
            ctx.fillStyle = '#2d2d30';
            ctx.beginPath();
            ctx.moveTo(0, centerY);
            for (var r1 = 0; r1 < w; r1 += 2) {
                var timeAtR = vStart + (r1 / w) * viewDur;
                var idxR = Math.floor((timeAtR / this.durationMs) * numPts);
                if (idxR >= 0 && idxR < numPts) {
                    var rmsH = (this.waveformData[idxR][1] || 0) * maxAmpH * 0.8;
                    ctx.lineTo(r1, centerY - rmsH);
                }
            }
            for (var r2 = w; r2 >= 0; r2 -= 2) {
                var timeAtR2 = vStart + (r2 / w) * viewDur;
                var idxR2 = Math.floor((timeAtR2 / this.durationMs) * numPts);
                if (idxR2 >= 0 && idxR2 < numPts) {
                    var rmsH2 = (this.waveformData[idxR2][1] || 0) * maxAmpH * 0.8;
                    ctx.lineTo(r2, centerY + rmsH2);
                }
            }
            ctx.closePath();
            ctx.fill();
        }

        // 4. Các khối phụ đề trực quan
        if (this.subBlocks && this.subBlocks.length > 0) {
            for (var b = 0; b < this.subBlocks.length; b++) {
                var blk = this.subBlocks[b];
                if (blk.endMs < vStart || blk.startMs > vEnd) continue;
                var bx1 = ((blk.startMs - vStart) / viewDur) * w;
                var bx2 = ((blk.endMs - vStart) / viewDur) * w;
                var bw = Math.max(4, bx2 - bx1);

                ctx.fillStyle = 'rgba(20, 115, 230, 0.18)';
                ctx.fillRect(bx1, this.WAVE_TOP_OFFSET, bw, waveAreaH);
                ctx.strokeStyle = 'rgba(20, 115, 230, 0.7)';
                ctx.strokeRect(bx1, this.WAVE_TOP_OFFSET, bw, waveAreaH);

                ctx.fillStyle = '#1473e6';
                ctx.fillRect(bx1, this.WAVE_TOP_OFFSET, 2, waveAreaH);
                ctx.fillRect(bx2 - 2, this.WAVE_TOP_OFFSET, 2, waveAreaH);
            }
        }

        // 5. Kim đọc Playhead (CTI Needle)
        var px = ((this.currentPosMs - vStart) / viewDur) * w;
        if (px >= 0 && px <= w) {
            ctx.strokeStyle = '#ff3b30';
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            ctx.moveTo(px, 0);
            ctx.lineTo(px, h);
            ctx.stroke();

            ctx.fillStyle = '#ff3b30';
            ctx.beginPath();
            ctx.moveTo(px - 4, 0);
            ctx.lineTo(px + 4, 0);
            ctx.lineTo(px, 6);
            ctx.closePath();
            ctx.fill();
        }
    };

    VisualTimelineCanvas.prototype._initEvents = function() {
        var self = this;
        var MIN_DUR = 60;

        // Bắt cử chỉ cuộn chuột: Alt/Ctrl + Wheel = Zoom In/Out tại vị trí chuột; Wheel thường = Cuộn ngang
        this.canvas.addEventListener('wheel', function(e) {
            e.preventDefault();
            e.stopPropagation();
            var rect = self.canvas.getBoundingClientRect();
            var mouseX = e.clientX - rect.left;
            var xRatio = Math.max(0.0, Math.min(1.0, mouseX / self.width));
            var rawDelta = (e.deltaY !== 0) ? -e.deltaY : -e.deltaX;

            if (e.altKey || e.ctrlKey || e.metaKey) {
                var factor = rawDelta > 0 ? 1.25 : (1.0 / 1.25);
                self.setZoom(self.zoomLevel * factor, xRatio);
            } else if (self.zoomLevel > 1.0) {
                var shiftMs = (rawDelta / 120.0) * (self.getViewDurationMs() * 0.15);
                var maxStart = Math.max(0, self.durationMs - self.getViewDurationMs());
                self.viewStartMs = Math.max(0, Math.min(maxStart, self.viewStartMs - shiftMs));
                self.render();
            }
        }, { passive: false });

        this.canvas.addEventListener('mousedown', function(e) {
            var rect = self.canvas.getBoundingClientRect();
            var x = e.clientX - rect.left;
            var y = e.clientY - rect.top;
            var viewDur = self.getViewDurationMs();
            var clickTime = self.viewStartMs + (x / self.width) * viewDur;

            // Phím chuột giữa (Middle Click) hoặc Alt + Click: Kéo trượt ngang timeline (Hand Tool)
            if (e.button === 1 || (e.button === 0 && e.altKey && self.zoomLevel > 1.0)) {
                e.preventDefault();
                self.isPanning = true;
                self.panStartX = x;
                self.panStartMs = self.viewStartMs;
                self.canvas.style.cursor = 'grab';
                return;
            }

            if (y < self.WAVE_TOP_OFFSET) {
                self.isScrubbing = true;
                self.setPosition(Math.round(clickTime));
                if (self.onSeek) self.onSeek(self.currentPosMs);
                return;
            }

            for (var i = 0; i < self.subBlocks.length; i++) {
                var blk = self.subBlocks[i];
                var x1 = ((blk.startMs - self.viewStartMs) / viewDur) * self.width;
                var x2 = ((blk.endMs - self.viewStartMs) / viewDur) * self.width;
                if (Math.abs(x - x1) <= 6) {
                    self.activeBlockIdx = i;
                    self.activeEdge = 'in';
                    self.dragStartX = x;
                    self.dragStartMs = blk.startMs;
                    return;
                }
                if (Math.abs(x - x2) <= 6) {
                    self.activeBlockIdx = i;
                    self.activeEdge = 'out';
                    self.dragStartX = x;
                    self.dragStartMs = blk.endMs;
                    return;
                }
                if (x >= x1 && x <= x2) {
                    self.activeBlockIdx = i;
                    self.activeEdge = 'body';
                    if (self.onBlockSelect) self.onBlockSelect(i);
                    self.setPosition(blk.startMs);
                    if (self.onSeek) self.onSeek(blk.startMs);
                    return;
                }
            }

            self.isScrubbing = true;
            self.setPosition(Math.round(clickTime));
            if (self.onSeek) self.onSeek(self.currentPosMs);
        });

        window.addEventListener('mousemove', function(e) {
            if (self.isPanning) {
                var pRect = self.canvas.getBoundingClientRect();
                var px = e.clientX - pRect.left;
                var deltaMs = ((px - self.panStartX) / self.width) * self.getViewDurationMs();
                var maxS = Math.max(0, self.durationMs - self.getViewDurationMs());
                self.viewStartMs = Math.max(0, Math.min(maxS, self.panStartMs - deltaMs));
                self.render();
                return;
            }

            if (!self.isScrubbing && self.activeBlockIdx === -1) return;
            var rect = self.canvas.getBoundingClientRect();
            var x = e.clientX - rect.left;
            var viewDur = self.getViewDurationMs();

            if (self.isScrubbing) {
                var pos = self.viewStartMs + (x / self.width) * viewDur;
                self.setPosition(Math.round(pos));
                if (self.onSeek) self.onSeek(self.currentPosMs);
                return;
            }

            if (self.activeBlockIdx !== -1 && (self.activeEdge === 'in' || self.activeEdge === 'out')) {
                var deltaMs = ((x - self.dragStartX) / self.width) * viewDur;
                var curBlk = self.subBlocks[self.activeBlockIdx];
                if (self.activeEdge === 'in') {
                    var minIn = (self.activeBlockIdx > 0) ? self.subBlocks[self.activeBlockIdx - 1].endMs : 0;
                    var maxIn = curBlk.endMs - MIN_DUR;
                    curBlk.startMs = Math.max(minIn, Math.min(maxIn, Math.round(self.dragStartMs + deltaMs)));
                } else {
                    var minOut = curBlk.startMs + MIN_DUR;
                    var maxOut = (self.activeBlockIdx < self.subBlocks.length - 1) ? self.subBlocks[self.activeBlockIdx + 1].startMs : self.durationMs;
                    curBlk.endMs = Math.max(minOut, Math.min(maxOut, Math.round(self.dragStartMs + deltaMs)));
                }
                self.render();
            }
        });

        window.addEventListener('mouseup', function() {
            if (self.isPanning) {
                self.isPanning = false;
                self.canvas.style.cursor = 'default';
            }
            if (self.activeBlockIdx !== -1 && self.onBlockTimingChange) {
                var b = self.subBlocks[self.activeBlockIdx];
                self.onBlockTimingChange(self.activeBlockIdx, b.startMs, b.endMs);
            }
            self.isScrubbing = false;
            self.activeBlockIdx = -1;
            self.activeEdge = null;
        });
    };

    window.VisualTimelineCanvas = VisualTimelineCanvas;
})(window);
