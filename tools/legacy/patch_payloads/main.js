document.addEventListener('DOMContentLoaded', function() {
    // DOM Elements
    var selectAudioSource = document.getElementById('select-audio-source');
    var btnRefreshSources = document.getElementById('btn-refresh-sources');
    var badgeTargetClip = document.getElementById('badge-target-clip');

    var btnImportSequence = document.getElementById('btn-import-sequence');
    var btnAiTranscribe = document.getElementById('btn-ai-transcribe');
    var btnOpenFile = document.getElementById('btn-open-file');
    var btnUndo = document.getElementById('btn-undo');
    var btnRedo = document.getElementById('btn-redo');
    var btnFormatMenu = document.getElementById('btn-format-menu');
    var formatDropdown = document.getElementById('format-dropdown');
    var btnSearchToggle = document.getElementById('btn-search-toggle');
    var btnViewToggle = document.getElementById('btn-view-toggle');
    var btnApplyTimeline = document.getElementById('btn-apply-timeline');
    var btnClearScript = document.getElementById('btn-clear-script');
    var btnQuickUndo = document.getElementById('btn-quick-undo');
    
    var searchBar = document.getElementById('search-bar');
    var inputFind = document.getElementById('input-find');
    var inputReplace = document.getElementById('input-replace');
    var btnDoFind = document.getElementById('btn-do-find');
    var btnDoReplaceAll = document.getElementById('btn-do-replace-all');
    var btnCloseSearch = document.getElementById('btn-close-search');

    var blocksView = document.getElementById('blocks-view');
    var docView = document.getElementById('doc-view');
    var docTextArea = document.getElementById('doc-text-area');
    var emptyView = document.getElementById('empty-view');
    var filePicker = document.getElementById('file-picker');

    var backendDot = document.getElementById('backend-dot');
    var backendText = document.getElementById('backend-text');
    var statusMsg = document.getElementById('status-msg');
    var statsMsg = document.getElementById('stats-msg');

    // State Management
    var blocks = [];
    var originalBlocks = [];
    var undoStack = [];
    var redoStack = [];
    var MAX_HISTORY_STEPS = 40;

    var currentView = 'blocks';
    var isBackendOnline = false;
    var isProcessing = false;
    var currentTargetInfo = null;
    var currentSrtSourcePath = '';
    var API_BASE_URL = 'http://127.0.0.1:8765';

    var activePlayheadIndex = -1;
    var autoSyncTimer = null;
    var isAutoSyncing = false;

    var csInterface = (typeof CSInterface !== 'undefined') ? new CSInterface() : null;

    function setStatus(text, showUndoBtn) {
        if (statusMsg) statusMsg.textContent = text;
        if (btnQuickUndo) {
            btnQuickUndo.style.display = (showUndoBtn && undoStack.length > 0) ? 'inline-block' : 'none';
        }
    }

    // --- MEMENTO HISTORY ENGINE ---
    function pushSnapshot() {
        var snapshot = JSON.stringify(blocks);
        if (undoStack.length > 0 && undoStack[undoStack.length - 1] === snapshot) {
            return;
        }
        undoStack.push(snapshot);
        if (undoStack.length > MAX_HISTORY_STEPS) {
            undoStack.shift();
        }
        redoStack = [];
        updateUndoRedoControls();
        saveToLocalStorage();
    }

    function undo() {
        if (undoStack.length === 0) {
            setStatus('Không còn thao tác nào để hoàn tác.');
            return;
        }
        redoStack.push(JSON.stringify(blocks));
        var previousState = undoStack.pop();
        blocks = JSON.parse(previousState);
        renderUI();
        updateUndoRedoControls();
        saveToLocalStorage();
        scheduleAutoSyncToTimeline();
        setStatus('Đã hoàn tác.');
    }

    function redo() {
        if (redoStack.length === 0) {
            setStatus('Không còn thao tác nào để làm lại.');
            return;
        }
        undoStack.push(JSON.stringify(blocks));
        var nextState = redoStack.pop();
        blocks = JSON.parse(nextState);
        renderUI();
        updateUndoRedoControls();
        saveToLocalStorage();
        scheduleAutoSyncToTimeline();
        setStatus('Đã làm lại.');
    }

    function updateUndoRedoControls() {
        if (btnUndo) btnUndo.disabled = (undoStack.length === 0);
        if (btnRedo) btnRedo.disabled = (redoStack.length === 0);
        if (btnQuickUndo) {
            btnQuickUndo.style.display = (undoStack.length > 0 && blocks.length === 0) ? 'inline-block' : 'none';
        }
    }

    function saveToLocalStorage() {
        try {
            var seqKey = (currentTargetInfo && currentTargetInfo.sequenceId) ? currentTargetInfo.sequenceId : 'default';
            if (blocks && blocks.length > 0) {
                localStorage.setItem('auto_caption_active_' + seqKey, JSON.stringify(blocks));
                localStorage.setItem('auto_caption_source_' + seqKey, currentSrtSourcePath || '');
            }
            if (originalBlocks && originalBlocks.length > 0) {
                localStorage.setItem('auto_caption_orig_' + seqKey, JSON.stringify(originalBlocks));
            }
        } catch (e) {}
    }

    function restoreOriginal() {
        if (!originalBlocks || originalBlocks.length === 0) {
            setStatus('Chưa có bản gốc được lưu trong phiên này.');
            return;
        }
        pushSnapshot();
        blocks = JSON.parse(JSON.stringify(originalBlocks));
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã khôi phục hoàn toàn về bản gốc ban đầu!');
    }

    function restoreLastSession() {
        try {
            var seqKey = (currentTargetInfo && currentTargetInfo.sequenceId) ? currentTargetInfo.sequenceId : 'default';
            var cached = localStorage.getItem('auto_caption_active_' + seqKey);
            if (cached) {
                pushSnapshot();
                blocks = JSON.parse(cached);
                currentSrtSourcePath = localStorage.getItem('auto_caption_source_' + seqKey) || '';
                var orig = localStorage.getItem('auto_caption_orig_' + seqKey);
                if (orig) originalBlocks = JSON.parse(orig);
                renderUI();
                scheduleAutoSyncToTimeline();
                setStatus('Đã khôi phục ' + blocks.length + ' khối từ phiên trước.');
            } else {
                setStatus('Không tìm thấy phiên làm việc cũ.');
            }
        } catch (e) {
            setStatus('Lỗi khôi phục: ' + e.message);
        }
    }

    document.addEventListener('keydown', function(e) {
        if (e.target && (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT')) {
            if (e.ctrlKey && e.key === 'z' && !e.shiftKey && e.target === docTextArea) return;
        }
        if (e.ctrlKey && (e.key === 'z' || e.key === 'Z')) {
            if (e.shiftKey) {
                e.preventDefault();
                redo();
            } else {
                e.preventDefault();
                undo();
            }
        } else if (e.ctrlKey && (e.key === 'y' || e.key === 'Y')) {
            e.preventDefault();
            redo();
        }
    });

    // --- TIMECODE CONVERTERS ---
    function msToSrtTime(ms) {
        ms = Math.max(0, Math.floor(ms));
        var s = Math.floor(ms / 1000) % 60;
        var m = Math.floor(ms / 60000) % 60;
        var h = Math.floor(ms / 3600000);
        var rem = ms % 1000;
        var pad = function(n, z) { z = z || 2; return ('00' + n).slice(-z); };
        return pad(h) + ':' + pad(m) + ':' + pad(s) + ',' + pad(rem, 3);
    }

    function srtTimeToMs(str) {
        if (!str) return 0;
        var parts = str.replace(',', ':').replace('.', ':').split(':');
        if (parts.length < 4) return 0;
        return (parseInt(parts[0], 10) * 3600000) +
               (parseInt(parts[1], 10) * 60000) +
               (parseInt(parts[2], 10) * 1000) +
               parseInt(parts[3], 10);
    }

    // --- SRT PARSER & SANITIZER ---
    function parseSrtText(srtText) {
        if (!srtText) return [];
        var normalized = srtText.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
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

            var sMs = srtTimeToMs(match[1]);
            var eMs = srtTimeToMs(match[2]);
            if (eMs <= sMs) eMs = sMs + 500;

            parsed.push({
                id: idx + 1,
                startMs: sMs,
                endMs: eMs,
                text: text
            });
        });
        return sanitizeBlocks(parsed);
    }

    function sanitizeBlocks(sourceBlocks) {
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

            valid.push({
                id: valid.length + 1,
                startMs: s,
                endMs: e,
                text: txt
            });
            lastEnd = e;
        }
        return valid;
    }

    function buildSrtText() {
        var sanitized = sanitizeBlocks(blocks);
        var lines = [];
        sanitized.forEach(function(b, idx) {
            lines.push((idx + 1).toString());
            lines.push(msToSrtTime(b.startMs) + ' --> ' + msToSrtTime(b.endMs));
            lines.push(b.text.trim());
            lines.push('');
        });
        return '\uFEFF' + lines.join('\r\n');
    }

    // --- DEBOUNCED AUTO-SYNC TO TIMELINE CAPTION (0MS SEAMLESS REFRESH) ---
    function scheduleAutoSyncToTimeline() {
        if (autoSyncTimer) clearTimeout(autoSyncTimer);
        autoSyncTimer = setTimeout(function() {
            syncCaptionsDirectlyToTimeline();
        }, 800);
    }

    function syncCaptionsDirectlyToTimeline() {
        if (!csInterface || blocks.length === 0 || isAutoSyncing) return;
        if (typeof require === 'undefined') return;

        try {
            var os = require('os');
            var path = require('path');
            var fs = require('fs');
            var srtPayload = buildSrtText();

            if (!currentSrtSourcePath) {
                currentSrtSourcePath = path.join(os.tmpdir(), 'AutoCaption_' + Date.now() + '.srt');
            }

            fs.writeFileSync(currentSrtSourcePath, srtPayload, 'utf8');
            var safePath = currentSrtSourcePath.replace(/\\/g, '/');
            isAutoSyncing = true;

            // Thử refresh media nếu clip đã tồn tại trong sequence
            csInterface.evalScript('refreshTimelineCaption("' + safePath + '")', function(resStr) {
                isAutoSyncing = false;
                try {
                    var res = JSON.parse(resStr);
                    if (res && res.success) {
                        setStatus('Đã tự động đồng bộ phụ đề vào Timeline.');
                    }
                } catch (e) {}
            });
        } catch (syncErr) {
            isAutoSyncing = false;
        }
    }

    // --- FAST TIMING RE-RENDER (DÙNG TRONG KHI SCRUBBING CHUỘT) ---
    function updateBadgesOnly() {
        var cards = blocksView.querySelectorAll('.subtitle-card');
        for (var i = 0; i < cards.length && i < blocks.length; i++) {
            var b = blocks[i];
            var badges = cards[i].querySelectorAll('.time-badge');
            if (badges.length >= 2) {
                badges[0].textContent = msToSrtTime(b.startMs);
                badges[1].textContent = msToSrtTime(b.endMs);
            }
        }
    }

    // --- SHIFT + DRAG RIPPLE SCRUBBING ENGINE ---
    function attachTimeScrubHandler(badgeEl, blockIndex, isEndBadge) {
        badgeEl.addEventListener('mousedown', function(e) {
            e.preventDefault();
            e.stopPropagation();
            var startX = e.clientX;
            var isShift = e.shiftKey;
            var initialBlocks = JSON.parse(JSON.stringify(blocks));
            badgeEl.classList.add('scrubbing');
            document.body.style.cursor = 'ew-resize';
            var hasMoved = false;

            function onMouseMove(moveEvt) {
                var deltaX = moveEvt.clientX - startX;
                if (Math.abs(deltaX) > 2) hasMoved = true;
                // 1 px = 40ms
                var deltaMs = deltaX * 40;
                if (deltaMs === 0) return;

                if (isShift) {
                    // [GLOBAL RIPPLE SHIFT]: Tịnh tiến toàn bộ phụ đề
                    var minStart = initialBlocks[0].startMs;
                    var clampedDelta = Math.max(-minStart, deltaMs);

                    for (var k = 0; k < blocks.length; k++) {
                        blocks[k].startMs = Math.max(0, initialBlocks[k].startMs + clampedDelta);
                        blocks[k].endMs = Math.max(blocks[k].startMs + 100, initialBlocks[k].endMs + clampedDelta);
                    }
                    setStatus('Shift-Scrub: Dời toàn bộ ' + (clampedDelta >= 0 ? '+' : '') + clampedDelta + 'ms');
                } else {
                    // [LOCAL BLOCK SCRUB]: Tinh chỉnh khối hiện tại
                    var curB = blocks[blockIndex];
                    var initB = initialBlocks[blockIndex];
                    if (isEndBadge) {
                        curB.endMs = Math.max(curB.startMs + 100, initB.endMs + deltaMs);
                    } else {
                        curB.startMs = Math.max(0, Math.min(curB.endMs - 100, initB.startMs + deltaMs));
                    }
                    setStatus('Scrub #' + (blockIndex + 1) + ': ' + (deltaMs >= 0 ? '+' : '') + deltaMs + 'ms');
                }
                updateBadgesOnly();
            }

            function onMouseUp() {
                document.removeEventListener('mousemove', onMouseMove);
                document.removeEventListener('mouseup', onMouseUp);
                badgeEl.classList.remove('scrubbing');
                document.body.style.cursor = '';

                if (hasMoved) {
                    pushSnapshot();
                    renderUI();
                    scheduleAutoSyncToTimeline();
                } else {
                    // Nếu chỉ click chuột mà không rê: Jump playhead như bình thường
                    var targetMs = isEndBadge ? blocks[blockIndex].endMs : blocks[blockIndex].startMs;
                    jumpToTimeline(targetMs);
                }
            }

            document.addEventListener('mousemove', onMouseMove);
            document.addEventListener('mouseup', onMouseUp);
        });
    }

    // --- RENDER ENGINE ---
    function renderUI() {
        if (blocks.length === 0) {
            emptyView.style.display = 'flex';
            statsMsg.textContent = '0 khối | 00:00';
            blocksView.querySelectorAll('.subtitle-card').forEach(function(el) { el.remove(); });
            updateUndoRedoControls();
            return;
        }
        emptyView.style.display = 'none';

        var totalDurSec = blocks[blocks.length - 1].endMs / 1000;
        var mins = Math.floor(totalDurSec / 60);
        var secs = Math.floor(totalDurSec % 60);
        var pad = function(n) { return (n < 10 ? '0' : '') + n; };
        statsMsg.textContent = blocks.length + ' khối | ' + pad(mins) + ':' + pad(secs);

        if (currentView === 'blocks') {
            blocksView.style.display = 'flex';
            docView.style.display = 'none';
            blocksView.querySelectorAll('.subtitle-card').forEach(function(el) { el.remove(); });

            blocks.forEach(function(b, index) {
                var card = document.createElement('div');
                card.className = 'subtitle-card' + (index === activePlayheadIndex ? ' active-playback' : '');
                card.dataset.index = index;

                var header = document.createElement('div');
                header.className = 'card-header';

                var timeGroup = document.createElement('div');
                timeGroup.className = 'card-time-group';
                
                var spanIdx = document.createElement('span');
                spanIdx.className = 'card-idx';
                spanIdx.textContent = '#' + (index + 1);
                timeGroup.appendChild(spanIdx);

                var startBadge = document.createElement('span');
                startBadge.className = 'time-badge';
                startBadge.textContent = msToSrtTime(b.startMs);
                startBadge.title = 'Kéo: Chỉnh mốc In | Giữ Shift + Kéo: Dời TOÀN BỘ phụ đề | Nhấp: Định vị Playhead';
                attachTimeScrubHandler(startBadge, index, false);
                timeGroup.appendChild(startBadge);

                var arrow = document.createElement('span');
                arrow.className = 'time-arrow';
                arrow.textContent = '→';
                timeGroup.appendChild(arrow);

                var endBadge = document.createElement('span');
                endBadge.className = 'time-badge';
                endBadge.textContent = msToSrtTime(b.endMs);
                endBadge.title = 'Kéo: Chỉnh mốc Out | Giữ Shift + Kéo: Dời TOÀN BỘ phụ đề | Nhấp: Định vị Playhead';
                attachTimeScrubHandler(endBadge, index, true);
                timeGroup.appendChild(endBadge);

                header.appendChild(timeGroup);

                var toolsDiv = document.createElement('div');
                toolsDiv.className = 'card-tools';

                var btnPlay = document.createElement('button');
                btnPlay.className = 'btn-card';
                btnPlay.title = 'Nhảy tới Playhead (Timeline)';
                btnPlay.innerHTML = '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>';
                btnPlay.addEventListener('click', function(e) {
                    e.stopPropagation();
                    jumpToTimeline(b.startMs);
                });
                toolsDiv.appendChild(btnPlay);

                var btnSplit = document.createElement('button');
                btnSplit.className = 'btn-card';
                btnSplit.title = 'Tách khối';
                btnSplit.innerHTML = '<svg viewBox="0 0 24 24"><path d="M9.64 7.64c.23-.5.36-1.05.36-1.64 0-2.21-1.79-4-4-4S2 3.79 2 6s1.79 4 4 4c.59 0 1.14-.13 1.64-.36L10 12l-2.36 2.36C7.14 14.13 6.59 14 6 14c-2.21 0-4 1.79-4 4s1.79 4 4 4 4-1.79 4-4c0-.59-.13-1.14-.36-1.64L12 14l7 7h3v-1L9.64 7.64zM6 8c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2zm0 12c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2zm6-7.5c-.28 0-.5-.22-.5-.5s.22-.5.5-.5.5.22.5.5-.22.5-.5.5zM19 3l-6 6 2 2 7-7V3h-3z"/></svg>';
                btnSplit.addEventListener('click', function(e) {
                    e.stopPropagation();
                    splitBlock(index);
                });
                toolsDiv.appendChild(btnSplit);

                if (index < blocks.length - 1) {
                    var btnMerge = document.createElement('button');
                    btnMerge.className = 'btn-card';
                    btnMerge.title = 'Gộp với khối kế tiếp';
                    btnMerge.innerHTML = '<svg viewBox="0 0 24 24"><path d="M17 20.41L18.41 19 15 15.59 13.59 17 17 20.41zM7.5 8H11v5.59L5.59 19 7 20.41l6-6V8h3.5L12 3.5 7.5 8z"/></svg>';
                    btnMerge.addEventListener('click', function(e) {
                        e.stopPropagation();
                        mergeBlockWithNext(index);
                    });
                    toolsDiv.appendChild(btnMerge);
                }

                var btnDel = document.createElement('button');
                btnDel.className = 'btn-card';
                btnDel.title = 'Xóa khối này';
                btnDel.innerHTML = '<svg viewBox="0 0 24 24"><path d="M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"/></svg>';
                btnDel.addEventListener('click', function(e) {
                    e.stopPropagation();
                    deleteBlock(index);
                });
                toolsDiv.appendChild(btnDel);

                header.appendChild(toolsDiv);
                card.appendChild(header);

                var textarea = document.createElement('textarea');
                textarea.className = 'card-textarea';
                textarea.value = b.text;
                textarea.addEventListener('input', function() {
                    b.text = textarea.value;
                    scheduleAutoSyncToTimeline();
                });
                textarea.addEventListener('change', function() {
                    pushSnapshot();
                    scheduleAutoSyncToTimeline();
                });
                textarea.addEventListener('focus', function() {
                    card.classList.add('active');
                });
                textarea.addEventListener('blur', function() {
                    card.classList.remove('active');
                });

                card.appendChild(textarea);
                blocksView.appendChild(card);
            });
        } else {
            blocksView.style.display = 'none';
            docView.style.display = 'flex';
            docTextArea.value = buildDocText();
        }
        updateUndoRedoControls();
    }

    function buildDocText() {
        return blocks.map(function(b) { return b.text.trim(); }).join('\n\n');
    }

    function syncDocTextToBlocks() {
        var paragraphs = docTextArea.value.split(/\n+/).map(function(p) { return p.trim(); }).filter(Boolean);
        if (paragraphs.length === blocks.length) {
            pushSnapshot();
            paragraphs.forEach(function(txt, i) { blocks[i].text = txt; });
            scheduleAutoSyncToTimeline();
        }
    }

    function jumpToTimeline(timeMs) {
        if (!csInterface) return;
        var totalSec = timeMs / 1000.0;
        csInterface.evalScript('setTimelinePlayhead(' + totalSec.toFixed(3) + ')');
    }

    function splitBlock(index) {
        pushSnapshot();
        var b = blocks[index];
        var origEnd = b.endMs;
        var midMs = Math.floor((b.startMs + origEnd) / 2);

        var words = b.text.split(/\s+/);
        var half = Math.max(1, Math.floor(words.length / 2));
        var part1 = words.slice(0, half).join(' ');
        var part2 = words.slice(half).join(' ');

        b.endMs = midMs;
        b.text = part1;

        var newBlock = {
            id: Date.now() + Math.random(),
            startMs: midMs + 10,
            endMs: Math.max(midMs + 110, origEnd),
            text: part2 || '...'
        };

        blocks.splice(index + 1, 0, newBlock);
        blocks = sanitizeBlocks(blocks);
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã tách khối #' + (index + 1), true);
    }

    function mergeBlockWithNext(index) {
        if (index >= blocks.length - 1) return;
        pushSnapshot();
        var cur = blocks[index];
        var nxt = blocks[index + 1];
        cur.endMs = Math.max(cur.endMs, nxt.endMs);
        cur.text = (cur.text.trim() + ' ' + nxt.text.trim()).trim();
        blocks.splice(index + 1, 1);
        blocks = sanitizeBlocks(blocks);
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã gộp khối #' + (index + 1) + ' và #' + (index + 2), true);
    }

    function deleteBlock(index) {
        pushSnapshot();
        blocks.splice(index, 1);
        blocks = sanitizeBlocks(blocks);
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã xóa khối #' + (index + 1), true);
    }

    function applyCaseTransform(mode) {
        if (blocks.length === 0) return;
        pushSnapshot();
        blocks.forEach(function(b) {
            if (mode === 'upper') b.text = b.text.toUpperCase();
            else if (mode === 'lower') b.text = b.text.toLowerCase();
            else if (mode === 'sentence') {
                b.text = b.text.toLowerCase().replace(/(^|[.?!]\s+)([a-zà-ỹ])/g, function(m, p1, p2) {
                    return p1 + p2.toUpperCase();
                });
            } else if (mode === 'title') {
                b.text = b.text.toLowerCase().replace(/\b([a-zà-ỹ])/g, function(m, p) {
                    return p.toUpperCase();
                });
            }
        });
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã chuyển đổi kiểu chữ.', true);
    }

    function cleanFillerWords() {
        if (blocks.length === 0) return;
        var rx = /\b(ờ|ừm|ừ|à|ơ|hả|hử|kiểu như|thì là mà|dạ vâng|uhm|uh|um|ah|er)\b/gi;
        pushSnapshot();
        var count = 0;
        blocks.forEach(function(b) {
            var before = b.text;
            b.text = b.text.replace(rx, '').replace(/\s+/g, ' ').trim();
            if (b.text !== before) count++;
        });
        blocks = sanitizeBlocks(blocks);
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã dọn từ đệm rác (' + count + ' khối).', true);
    }

    function snapCaptions() {
        if (blocks.length < 2) return;
        pushSnapshot();
        var snapped = 0;
        for (var i = 0; i < blocks.length - 1; i++) {
            var gap = blocks[i + 1].startMs - blocks[i].endMs;
            if (gap > 0 && gap <= 800) {
                blocks[i].endMs = blocks[i + 1].startMs;
                snapped++;
            }
        }
        blocks = sanitizeBlocks(blocks);
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã snap khít ' + snapped + ' khối phụ đề (< 800ms).', true);
    }

    function rechunkWords(maxWords) {
        if (blocks.length === 0) return;
        maxWords = maxWords || 10;
        pushSnapshot();
        var fullText = blocks.map(function(b) { return b.text; }).join(' ');
        var words = fullText.split(/\s+/).filter(Boolean);
        if (words.length === 0) return;

        var totalDur = blocks[blocks.length - 1].endMs - blocks[0].startMs;
        var msPerWord = totalDur / words.length;
        var newBlocks = [];
        var curStart = blocks[0].startMs;

        for (var i = 0; i < words.length; i += maxWords) {
            var chunkWords = words.slice(i, i + maxWords);
            var dur = chunkWords.length * msPerWord;
            newBlocks.push({
                id: newBlocks.length + 1,
                startMs: Math.floor(curStart),
                endMs: Math.floor(curStart + dur),
                text: chunkWords.join(' ')
            });
            curStart += dur + 40;
        }
        blocks = sanitizeBlocks(newBlocks);
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã tái cấu trúc kịch bản theo ' + maxWords + ' từ/khối.', true);
    }

    // --- PLAYHEAD REAL-TIME HIGHLIGHT ENGINE (DAW 200MS POLLING LOOP) ---
    function updatePlayheadHighlightUI() {
        var cards = blocksView.querySelectorAll('.subtitle-card');
        cards.forEach(function(c) {
            var idx = parseInt(c.dataset.index, 10);
            if (idx === activePlayheadIndex) {
                if (!c.classList.contains('active-playback')) {
                    c.classList.add('active-playback');
                    c.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
                }
            } else {
                c.classList.remove('active-playback');
            }
        });
    }

    function pollTimelinePlayhead() {
        if (!csInterface || blocks.length === 0 || currentView !== 'blocks') return;
        csInterface.evalScript('getTimelinePlayheadSeconds()', function(result) {
            var sec = parseFloat(result);
            if (isNaN(sec) || sec < 0) return;
            var posMs = Math.floor(sec * 1000);

            var found = -1;
            for (var i = 0; i < blocks.length; i++) {
                if (posMs >= blocks[i].startMs && posMs <= blocks[i].endMs) {
                    found = i;
                    break;
                }
            }

            if (found !== activePlayheadIndex) {
                activePlayheadIndex = found;
                updatePlayheadHighlightUI();
            }
        });
    }
    setInterval(pollTimelinePlayhead, 200);

    // --- AUDIO SOURCE DISCOVERY & REFRESH ---
    function refreshAudioSources() {
        if (!csInterface) return;
        csInterface.evalScript('scanAudioSources()', function(result) {
            try {
                var sources = JSON.parse(result);
                selectAudioSource.innerHTML = '';
                if (sources.length === 0) {
                    var optNone = document.createElement('option');
                    optNone.value = '';
                    optNone.textContent = 'Chưa mở Sequence';
                    selectAudioSource.appendChild(optNone);
                    badgeTargetClip.textContent = 'Không có Sequence';
                    return;
                }
                sources.forEach(function(src) {
                    var opt = document.createElement('option');
                    opt.value = src.id;
                    opt.textContent = src.label;
                    selectAudioSource.appendChild(opt);
                });
                loadTargetClipInfo();
            } catch (e) {
                badgeTargetClip.textContent = 'Lỗi quét Track';
            }
        });
    }

    function loadTargetClipInfo() {
        if (!csInterface) return;
        var srcId = selectAudioSource.value || 'selection';
        csInterface.evalScript('getActiveMediaClipInfo("' + srcId + '")', function(result) {
            try {
                var res = JSON.parse(result);
                if (res.success && res.clips && res.clips.length > 0) {
                    currentTargetInfo = res;
                    if (res.count > 1) {
                        badgeTargetClip.textContent = res.count + ' clips (' + res.clips[0].name + '...)';
                        badgeTargetClip.title = 'Đã chọn ' + res.count + ' clip theo thứ tự Timeline.';
                    } else {
                        var c = res.clips[0];
                        var durStr = c.durationSec ? (Number(c.durationSec).toFixed(1) + 's') : '--';
                        badgeTargetClip.textContent = c.name + ' (' + durStr + ')';
                        badgeTargetClip.title = 'Đường dẫn: ' + c.mediaPath + '\nBắt đầu: ' + c.startSec + 's';
                    }
                } else {
                    currentTargetInfo = null;
                    badgeTargetClip.textContent = 'Chưa chọn clip âm thanh';
                    badgeTargetClip.title = res.error || 'Hãy chọn clip trên timeline hoặc đặt Playhead đúng vị trí.';
                }
            } catch (e) {
                badgeTargetClip.textContent = 'Chưa có clip';
            }
        });
    }

    if (btnRefreshSources) btnRefreshSources.addEventListener('click', refreshAudioSources);
    if (selectAudioSource) selectAudioSource.addEventListener('change', loadTargetClipInfo);

    // --- LẤY PHỤ ĐỀ TỪ TIMELINE ---
    if (btnImportSequence) {
        btnImportSequence.addEventListener('click', function() {
            if (!csInterface) {
                setStatus('Lỗi: Không tìm thấy CSInterface.');
                return;
            }
            setStatus('Đang quét phụ đề trên Sequence...');
            csInterface.evalScript('extractCaptionsFromSequence()', function(result) {
                try {
                    var res = JSON.parse(result);
                    var loaded = false;

                    if (res.success && res.srtPath && typeof require !== 'undefined') {
                        var fs = require('fs');
                        if (fs.existsSync(res.srtPath)) {
                            var rawContent = fs.readFileSync(res.srtPath, 'utf8');
                            pushSnapshot();
                            blocks = parseSrtText(rawContent);
                            originalBlocks = JSON.parse(JSON.stringify(blocks));
                            currentSrtSourcePath = res.srtPath;
                            renderUI();
                            setStatus('Đã nạp ' + blocks.length + ' khối từ: ' + res.clipName);
                            loaded = true;
                        }
                    }

                    if (!loaded && res.sequenceId) {
                        var cached = localStorage.getItem('auto_caption_active_' + res.sequenceId);
                        if (cached) {
                            pushSnapshot();
                            blocks = JSON.parse(cached);
                            currentSrtSourcePath = localStorage.getItem('auto_caption_source_' + res.sequenceId) || '';
                            var orig = localStorage.getItem('auto_caption_orig_' + res.sequenceId);
                            if (orig) originalBlocks = JSON.parse(orig);
                            renderUI();
                            setStatus('Đã khôi phục ' + blocks.length + ' khối từ cache của Sequence [' + res.sequenceName + '].');
                            loaded = true;
                        }
                    }

                    if (!loaded) {
                        setStatus('Chưa có phụ đề trong Project. Vui lòng chọn tệp .srt bên dưới.');
                        filePicker.click();
                    }
                } catch (e) {
                    setStatus('Lỗi phân tích phụ đề: ' + e.message);
                }
            });
        });
    }

    // --- HEALTH CHECK ---
    function checkBackend() {
        fetch(API_BASE_URL + '/api/health')
            .then(function(res) { return res.json(); })
            .then(function(data) {
                if (data.status === 'ok') {
                    if (!isBackendOnline) {
                        isBackendOnline = true;
                        backendDot.className = 'status-dot online';
                        backendText.textContent = 'AI Online';
                        setStatus('Sẵn sàng.');
                    }
                }
            })
            .catch(function() {
                isBackendOnline = false;
                backendDot.className = 'status-dot';
                backendText.textContent = 'AI Offline';
            });
    }
    checkBackend();
    setInterval(checkBackend, 3500);

    // --- 1-CLICK AI TRANSCRIBE (CHRONOLOGICAL MULTI-CLIP PIPELINE) ---
    btnAiTranscribe.addEventListener('click', function() {
        if (isProcessing) return;
        if (!isBackendOnline) {
            setStatus('Lỗi: AI Backend chưa chạy. Hãy mở ứng dụng chính.');
            return;
        }
        if (!csInterface) {
            setStatus('Lỗi: Không tìm thấy CSInterface.');
            return;
        }

        var srcId = selectAudioSource.value || 'selection';
        setStatus('Đang quét danh sách clip âm thanh...');
        btnAiTranscribe.disabled = true;
        isProcessing = true;

        csInterface.evalScript('getActiveMediaClipInfo("' + srcId + '")', function(result) {
            try {
                var clipRes = JSON.parse(result);
                if (!clipRes.success || !clipRes.clips || clipRes.clips.length === 0) {
                    isProcessing = false;
                    btnAiTranscribe.disabled = false;
                    setStatus(clipRes.error || 'Không tìm thấy clip âm thanh hợp lệ.');
                    return;
                }

                currentTargetInfo = clipRes;
                var clipCount = clipRes.clips.length;
                setStatus('AI đang nhận diện ' + clipCount + ' clip theo thứ tự Timeline...');

                var reqPayload = {
                    clips: clipRes.clips,
                    language: 'auto'
                };

                fetch(API_BASE_URL + '/api/transcribe', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(reqPayload)
                })
                .then(function(res) { return res.json(); })
                .then(function(data) {
                    isProcessing = false;
                    btnAiTranscribe.disabled = false;
                    if (!data.success) throw new Error(data.error || 'AI xử lý thất bại.');

                    if (data.srt_content) {
                        pushSnapshot();
                        blocks = parseSrtText(data.srt_content);
                        originalBlocks = JSON.parse(JSON.stringify(blocks));
                        currentSrtSourcePath = data.srt_path || '';
                        renderUI();
                        scheduleAutoSyncToTimeline();
                        setStatus('Hoàn tất! Đã nạp ' + blocks.length + ' khối phụ đề cho ' + (data.clip_count || clipCount) + ' clip.');
                    } else if (data.srt_path && typeof require !== 'undefined') {
                        var fs = require('fs');
                        var srtRaw = fs.readFileSync(data.srt_path, 'utf8');
                        pushSnapshot();
                        blocks = parseSrtText(srtRaw);
                        originalBlocks = JSON.parse(JSON.stringify(blocks));
                        currentSrtSourcePath = data.srt_path;
                        renderUI();
                        scheduleAutoSyncToTimeline();
                        setStatus('Hoàn tất! Đã nạp ' + blocks.length + ' khối phụ đề.');
                    }
                })
                .catch(function(err) {
                    isProcessing = false;
                    btnAiTranscribe.disabled = false;
                    setStatus('Lỗi AI: ' + err.message);
                });

            } catch (ex) {
                isProcessing = false;
                btnAiTranscribe.disabled = false;
                setStatus('Lỗi ExtendScript: ' + ex.message);
            }
        });
    });

    // --- OPEN FILE ---
    btnOpenFile.addEventListener('click', function() {
        filePicker.click();
    });
    filePicker.addEventListener('change', function(e) {
        var file = e.target.files[0];
        if (!file) return;
        var reader = new FileReader();
        reader.onload = function(evt) {
            pushSnapshot();
            blocks = parseSrtText(evt.target.result);
            originalBlocks = JSON.parse(JSON.stringify(blocks));
            currentSrtSourcePath = '';
            renderUI();
            scheduleAutoSyncToTimeline();
            setStatus('Đã mở: ' + file.name + ' (' + blocks.length + ' khối)');
        };
        reader.readAsText(file, 'utf-8');
        filePicker.value = '';
    });

    // --- INSERT TO TIMELINE (THỦ CÔNG HOẶC INITIAL INSERT) ---
    btnApplyTimeline.addEventListener('click', function() {
        if (blocks.length === 0) {
            setStatus('Kịch bản đang trống! Hãy nạp hoặc trích xuất trước.');
            return;
        }
        if (!csInterface) return;

        var srtPayload = buildSrtText();
        setStatus('Đang đồng bộ ' + blocks.length + ' khối vào Premiere...');
        btnApplyTimeline.disabled = true;

        try {
            var tempPath = '';
            if (typeof require !== 'undefined') {
                var os = require('os');
                var path = require('path');
                var fs = require('fs');
                
                if (!currentSrtSourcePath) {
                    currentSrtSourcePath = path.join(os.tmpdir(), 'AutoCaption_' + Date.now() + '.srt');
                }
                fs.writeFileSync(currentSrtSourcePath, srtPayload, 'utf8');
                tempPath = currentSrtSourcePath;
            } else {
                setStatus('Môi trường thiếu quyền ghi tệp tạm.');
                btnApplyTimeline.disabled = false;
                return;
            }

            var safeTemp = tempPath.replace(/\\/g, '/');
            var cmd = 'importSrtToTimelineCaption("' + safeTemp + '", 0.0)';

            csInterface.evalScript(cmd, function(result) {
                btnApplyTimeline.disabled = false;
                try {
                    var res = JSON.parse(result);
                    if (res.success) {
                        setStatus('Thành công: ' + res.message);
                        saveToLocalStorage();
                    } else {
                        setStatus('Lỗi: ' + (res.error || 'Không xác định'));
                    }
                } catch (e) {
                    setStatus('Lỗi JSX Response: ' + result);
                }
            });
        } catch (err) {
            btnApplyTimeline.disabled = false;
            setStatus('Lỗi ghi file tạm: ' + err.message);
        }
    });

    btnClearScript.addEventListener('click', function() {
        if (blocks.length === 0) return;
        pushSnapshot();
        blocks = [];
        currentSrtSourcePath = '';
        renderUI();
        setStatus('Đã đóng kịch bản.', true);
    });

    if (btnUndo) btnUndo.addEventListener('click', undo);
    if (btnRedo) btnRedo.addEventListener('click', redo);
    if (btnQuickUndo) btnQuickUndo.addEventListener('click', undo);

    // --- TOGGLE VIEW ---
    btnViewToggle.addEventListener('click', function() {
        if (currentView === 'blocks') {
            currentView = 'doc';
            btnViewToggle.title = 'Chế độ: Văn bản (Nhấp để chuyển sang Khối)';
        } else {
            syncDocTextToBlocks();
            currentView = 'blocks';
            btnViewToggle.title = 'Chế độ: Khối (Nhấp để chuyển sang Văn bản)';
        }
        renderUI();
    });

    // --- INLINE SEARCH & REPLACE ---
    btnSearchToggle.addEventListener('click', function() {
        searchBar.classList.toggle('active');
        if (searchBar.classList.contains('active')) inputFind.focus();
    });
    btnCloseSearch.addEventListener('click', function() {
        searchBar.classList.remove('active');
    });
    btnDoFind.addEventListener('click', function() {
        var query = inputFind.value.trim().toLowerCase();
        if (!query) return;
        var foundIdx = -1;
        for (var i = 0; i < blocks.length; i++) {
            if (blocks[i].text.toLowerCase().indexOf(query) !== -1) {
                foundIdx = i;
                break;
            }
        }
        if (foundIdx !== -1) {
            var card = blocksView.querySelector('.subtitle-card[data-index="' + foundIdx + '"]');
            if (card) {
                card.scrollIntoView({ behavior: 'smooth', block: 'center' });
                card.classList.add('active');
                setTimeout(function() { card.classList.remove('active'); }, 1500);
            }
            setStatus('Tìm thấy tại #' + (foundIdx + 1));
        } else {
            setStatus('Không tìm thấy: "' + query + '"');
        }
    });
    btnDoReplaceAll.addEventListener('click', function() {
        var f = inputFind.value;
        var r = inputReplace.value;
        if (!f) return;
        pushSnapshot();
        var count = 0;
        blocks.forEach(function(b) {
            if (b.text.indexOf(f) !== -1) {
                b.text = b.text.split(f).join(r);
                count++;
            }
        });
        renderUI();
        scheduleAutoSyncToTimeline();
        setStatus('Đã thay thế ' + count + ' vị trí.', true);
    });

    // --- DROPDOWN FLOATING ENGINE ---
    btnFormatMenu.addEventListener('click', function(e) {
        e.stopPropagation();
        var isShown = formatDropdown.classList.contains('show');
        if (isShown) {
            formatDropdown.classList.remove('show');
        } else {
            var rect = btnFormatMenu.getBoundingClientRect();
            var targetLeft = rect.left;
            var dropdownWidth = 200;
            if (targetLeft + dropdownWidth > window.innerWidth) {
                targetLeft = Math.max(4, window.innerWidth - dropdownWidth - 6);
            }
            formatDropdown.style.top = (rect.bottom + 2) + 'px';
            formatDropdown.style.left = targetLeft + 'px';
            formatDropdown.classList.add('show');
        }
    });

    document.addEventListener('click', function(e) {
        if (!formatDropdown.contains(e.target) && e.target !== btnFormatMenu) {
            formatDropdown.classList.remove('show');
        }
    });

    function closeFormatMenu() {
        formatDropdown.classList.remove('show');
    }

    document.getElementById('act-snap-captions').addEventListener('click', function() { snapCaptions(); closeFormatMenu(); });
    document.getElementById('act-clean-fillers').addEventListener('click', function() { cleanFillerWords(); closeFormatMenu(); });
    document.getElementById('act-case-sentence').addEventListener('click', function() { applyCaseTransform('sentence'); closeFormatMenu(); });
    document.getElementById('act-case-title').addEventListener('click', function() { applyCaseTransform('title'); closeFormatMenu(); });
    document.getElementById('act-case-upper').addEventListener('click', function() { applyCaseTransform('upper'); closeFormatMenu(); });
    document.getElementById('act-case-lower').addEventListener('click', function() { applyCaseTransform('lower'); closeFormatMenu(); });
    document.getElementById('act-rechunk').addEventListener('click', function() { rechunkWords(10); closeFormatMenu(); });
    document.getElementById('act-restore-original').addEventListener('click', function() { restoreOriginal(); closeFormatMenu(); });
    document.getElementById('act-restore-session').addEventListener('click', function() { restoreLastSession(); closeFormatMenu(); });

    setTimeout(function() {
        refreshAudioSources();
    }, 400);

    renderUI();
});