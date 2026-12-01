/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * Main UI Controller: Tự động hoá 1-Chạm đưa phụ đề vào Timeline Premiere ngay sau khi Generate.
 */
document.addEventListener('DOMContentLoaded', function() {
    'use strict';

    // UI References
    var selectAudioSource = document.getElementById('select-audio-source');
    var btnRefreshSources = document.getElementById('btn-refresh-sources');
    var btnImportSequence = document.getElementById('btn-import-sequence');
    var btnSrtMenu = document.getElementById('btn-srt-menu');
    var srtDropdown = document.getElementById('srt-dropdown');
    var actSrtOpenFile = document.getElementById('act-srt-open-file');
    var actSrtFromSelection = document.getElementById('act-srt-from-selection');
    var srtProjectList = document.getElementById('srt-project-list');
    var actSrtSaveSource = document.getElementById('act-srt-save-source');
    var inputSrtFile = document.getElementById('input-srt-file');
    var btnEmptyOpenSrt = document.getElementById('btn-empty-open-srt');
    var btnEmptyProjectSrt = document.getElementById('btn-empty-project-srt');
    var srtDropOverlay = document.getElementById('srt-drop-overlay');
    var srtSourceBadge = document.getElementById('srt-source-badge');
    var srtSuggestBanner = document.getElementById('srt-suggest-banner');
    var srtSuggestText = document.getElementById('srt-suggest-text');
    var btnSrtSuggestLoad = document.getElementById('btn-srt-suggest-load');
    var btnSrtSuggestClose = document.getElementById('btn-srt-suggest-close');
    var actSrtSyncTopology = document.getElementById('act-srt-sync-topology');
    var srtRecentList = document.getElementById('srt-recent-list');
    var btnAiTranscribe = document.getElementById('btn-ai-transcribe');
    var btnUndo = document.getElementById('btn-undo');
    var btnRedo = document.getElementById('btn-redo');
    var btnFormatMenu = document.getElementById('btn-format-menu');
    var formatDropdown = document.getElementById('format-dropdown');
    var btnZoomOut = document.getElementById('btn-zoom-out');
    var btnZoomReset = document.getElementById('btn-zoom-reset');
    var btnZoomIn = document.getElementById('btn-zoom-in');
    var btnCutAction = document.getElementById('btn-cut-action');
    var cutTimelineModal = document.getElementById('cut-timeline-modal');
    var btnCloseCutModalX = document.getElementById('btn-close-cut-modal-x');
    var btnCancelCutModal = document.getElementById('btn-cancel-cut-modal');
    var btnConfirmCutAction = document.getElementById('btn-confirm-cut-action');
    var selectCutTargetTracks = document.getElementById('select-cut-target-tracks');
    var groupSpecificVTrack = document.getElementById('group-specific-vtrack');
    var selectCutSpecificVTrack = document.getElementById('select-cut-specific-vtrack');
    var cutScopeText = document.getElementById('cut-scope-text');
    var chkCutIn = document.getElementById('chk-cut-in');
    var chkCutOut = document.getElementById('chk-cut-out');
    var chkCutMerged = document.getElementById('chk-cut-merged');
    var chkCloseGaps = document.getElementById('chk-close-gaps');
    var inputCutPadIn = document.getElementById('input-cut-pad-in');
    var inputCutPadOut = document.getElementById('input-cut-pad-out');

    var selectCutPacing = document.getElementById('select-cut-pacing');
    var inputCutPacingExact = document.getElementById('input-cut-pacing-exact');
    var inputCutPacingMin = document.getElementById('input-cut-pacing-min');
    var inputCutPacingMax = document.getElementById('input-cut-pacing-max');

    if (selectCutPacing) {
        selectCutPacing.addEventListener('change', function() {
            document.getElementById('group-cut-pacing-exact').style.display = selectCutPacing.value === 'fixed' ? 'block' : 'none';
            document.getElementById('group-cut-pacing-rand').style.display = selectCutPacing.value === 'random' ? 'flex' : 'none';
        });
    }

    if (selectCutTargetTracks && groupSpecificVTrack) {
        selectCutTargetTracks.addEventListener('change', function() {
            var val = selectCutTargetTracks.value;
            var needVTrack = (val === 'source_audio_and_specific_video' || val === 'specific_video_only');
            groupSpecificVTrack.style.display = needVTrack ? 'block' : 'none';
        });
    }
    var btnSearchToggle = document.getElementById('btn-search-toggle');
    var btnApplyTimeline = document.getElementById('btn-apply-timeline');
    var applyDropdown = document.getElementById('apply-dropdown');
    var actApplyCaptionTrack = document.getElementById('act-apply-caption-track');
    var actApplyGraphicTrack = document.getElementById('act-apply-graphic-track');
    var btnSettingsToggle = document.getElementById('btn-settings-toggle');
    var settingsModal = document.getElementById('settings-modal');
    var btnCloseSettingsX = document.getElementById('btn-close-settings-x');
    var btnCancelSettings = document.getElementById('btn-cancel-settings');
    var btnSaveSettings = document.getElementById('btn-save-settings');
    var settingApiUrl = document.getElementById('setting-api-url');
    var settingAutoImportMode = document.getElementById('setting-auto-import-mode');
    var settingAutoRazorSplit = document.getElementById('setting-auto-razor-split');
    var settingDefaultWords = document.getElementById('setting-default-words');
    var settingDefaultLines = document.getElementById('setting-default-lines');
    var settingDefaultPause = document.getElementById('setting-default-pause');
    var btnClearScript = document.getElementById('btn-clear-script');
    var btnQuickUndo = document.getElementById('btn-quick-undo');
    var searchBar = document.getElementById('search-bar');
    var inputFind = document.getElementById('input-find');
    var inputReplace = document.getElementById('input-replace');
    var btnDoFind = document.getElementById('btn-do-find');
    var btnDoReplaceAll = document.getElementById('btn-do-replace-all');
    var btnCloseSearch = document.getElementById('btn-close-search');
    var blocksView = document.getElementById('blocks-view');
    var emptyView = document.getElementById('empty-view');
    var backendDot = document.getElementById('backend-dot');
    var backendText = document.getElementById('backend-text');
    var statusMsg = document.getElementById('status-msg');
    var statsMsg = document.getElementById('stats-msg');
    var timelineCanvasEl = document.getElementById('timeline-canvas');

    // Modal Elements Cho Phép Chọn Video Track Đích khi Xuất MOGRT
    var graphicTrackModal = document.getElementById('graphic-track-modal');
    var modalSelectVideoTrack = document.getElementById('modal-select-video-track');
    var selectMogrtPreset = document.getElementById('select-mogrt-preset');
    var inputMogrtPath = document.getElementById('input-mogrt-path');
    var btnBrowseMogrt = document.getElementById('btn-browse-mogrt');
    var inputMogrtFile = document.getElementById('input-mogrt-file');
    var chkMogrtClearTrack = document.getElementById('chk-mogrt-clear-track');
    var btnCancelGraphicModal = document.getElementById('btn-cancel-graphic-modal');
    var btnConfirmGraphicModal = document.getElementById('btn-confirm-graphic-modal');
    var settingMogrtTrack = document.getElementById('setting-mogrt-track');
    var explicitXmlMode = false;

    // State Management
    var blocks = [];
    var originalBlocks = [];
    var lastActiveCardIndex = -1;
    var lastActiveCursorPos = -1;
    var isBackendOnline = false;
    var isProcessing = false;
    var currentTargetInfo = null;
    var currentSrtPath = null;
    var currentSrtName = '';
    var lastClipTopologyFp = '';
    var masterAnchoredBlocks = [];
    var suggestedSrt = null;
    var dismissedSuggestKey = '';
    var hasWaveformPeaks = false;
    var activePlayheadIndex = -1;
    var API_BASE_URL = 'http://127.0.0.1:8765';

    var csInterface = (typeof CSInterface !== 'undefined') ? new CSInterface() : null;
    var historyMgr = new window.HistoryManager(40);
    var bridge = new window.TimelineBridge(csInterface);
    var visualTimeline = new window.VisualTimelineCanvas(timelineCanvasEl);

    // [QUAN TRỌNG - BIDIRECTIONAL SYNC STATE]: Quản lý trạng thái đồng bộ 2 chiều
    var lastKnownTimelineFingerprint = "";
    var lastKnownMogrtFingerprint = "";
    var lastRealtimeMogrtFp = "";
    var lastRealtimeCapFp = "";
    var lastRealtimeAudioFp = "";
    var realtimeAudioSyncTimer = null;
    var realtimeTextPollCounter = 0;
    var isMogrtBound = false;
    var isUserInteracting = false;
    var isSyncingFromTimeline = false;

    var autoImportMode = localStorage.getItem('auto_caption_import_mode') || 'graphic_track';
    var savedMogrtPath = localStorage.getItem('cfg_mogrt_path') || '';

    function discoverLocalMogrtTemplates() {
        var found = [];
        var seen = {};
        if (typeof require === 'undefined') return found;
        try {
            var fs = require('fs');
            var path = require('path');

            function pushMogrt(fullPath, label, group) {
                if (!fullPath) return;
                var norm = fullPath.toLowerCase().split('\\').join('/');
                if (seen[norm]) return;
                try {
                    if (fs.existsSync(fullPath) && fs.statSync(fullPath).isFile()) {
                        seen[norm] = true;
                        found.push({ path: fullPath, label: label, group: group });
                    }
                } catch (eStat) {}
            }

            function collectDir(dirPath, groupPrefix, priorityNames) {
                try {
                    if (!fs.existsSync(dirPath)) return;
                    var entries = fs.readdirSync(dirPath);
                    var mogrts = entries.filter(function(f) { return /\.mogrt$/i.test(f); });
                    if (priorityNames && priorityNames.length > 0) {
                        priorityNames.forEach(function(pName) {
                            var match = mogrts.find(function(m) { return m.toLowerCase() === pName.toLowerCase(); });
                            if (match) pushMogrt(path.join(dirPath, match), '[' + groupPrefix + '] ' + match, groupPrefix);
                        });
                    }
                    mogrts.sort();
                    mogrts.forEach(function(m) {
                        pushMogrt(path.join(dirPath, m), '[' + groupPrefix + '] ' + m, groupPrefix);
                    });
                } catch (eDir) {}
            }

            var pfDirs = [];
            if (process.env.ProgramFiles) pfDirs.push(process.env.ProgramFiles);
            if (pfDirs.indexOf('C:\\Program Files') === -1) pfDirs.push('C:\\Program Files');

            pfDirs.forEach(function(pf) {
                var adobeDir = path.join(pf, 'Adobe');
                try {
                    if (!fs.existsSync(adobeDir)) return;
                    var prFolders = fs.readdirSync(adobeDir).filter(function(d) {
                        return /^Adobe Premiere Pro/i.test(d);
                    }).sort().reverse();
                    prFolders.forEach(function(prName) {
                        var egRoot = path.join(adobeDir, prName, 'Essential Graphics');
                        collectDir(path.join(egRoot, 'Captions and Subtitles'), 'Premiere', [
                            'Simple Web Caption.mogrt',
                            'Modern Web Caption.mogrt',
                            'Bold Web Caption.mogrt',
                            'Classic Web Caption.mogrt'
                        ]);
                        pushMogrt(path.join(egRoot, 'Basic Title.mogrt'), '[Premiere] Basic Title.mogrt', 'Premiere');
                    });
                } catch (eAdobe) {}
            });

            if (process.env.APPDATA) {
                var userMogrtDir = path.join(process.env.APPDATA, 'Adobe', 'Common', 'Motion Graphics Templates');
                collectDir(userMogrtDir, 'User', []);
                try {
                    if (fs.existsSync(userMogrtDir)) {
                        fs.readdirSync(userMogrtDir).forEach(function(sub) {
                            var subPath = path.join(userMogrtDir, sub);
                            try {
                                if (fs.statSync(subPath).isDirectory()) collectDir(subPath, 'User', []);
                            } catch (eSub) {}
                        });
                    }
                } catch (eUser) {}
            }
        } catch (eAll) {}
        return found;
    }

    function resolveDefaultMogrtPath() {
        if (typeof require === 'undefined') return savedMogrtPath || '';
        try {
            var fs = require('fs');
            if (savedMogrtPath && fs.existsSync(savedMogrtPath)) return savedMogrtPath;
        } catch (eChk) {}
        var list = discoverLocalMogrtTemplates();
        if (list.length > 0) {
            savedMogrtPath = list[0].path;
            localStorage.setItem('cfg_mogrt_path', savedMogrtPath);
            return savedMogrtPath;
        }
        return '';
    }

    function populateMogrtPresetSelect(selectedPath) {
        if (!selectMogrtPreset) return;
        var list = discoverLocalMogrtTemplates();
        selectMogrtPreset.innerHTML = '';
        list.forEach(function(item) {
            var opt = document.createElement('option');
            opt.value = item.path;
            opt.textContent = item.label;
            selectMogrtPreset.appendChild(opt);
        });
        var optCustom = document.createElement('option');
        optCustom.value = '__custom__';
        optCustom.textContent = 'Chọn file .mogrt khác...';
        selectMogrtPreset.appendChild(optCustom);

        var optXml = document.createElement('option');
        optXml.value = '__xml__';
        optXml.textContent = 'Graphic XML cơ bản (không dùng .mogrt)';
        selectMogrtPreset.appendChild(optXml);

        if (explicitXmlMode) {
            selectMogrtPreset.value = '__xml__';
            return;
        }
        var target = selectedPath || resolveDefaultMogrtPath();
        if (target) {
            var matched = false;
            for (var i = 0; i < selectMogrtPreset.options.length; i++) {
                if (selectMogrtPreset.options[i].value.toLowerCase() === target.toLowerCase()) {
                    selectMogrtPreset.selectedIndex = i;
                    matched = true;
                    break;
                }
            }
            if (!matched) selectMogrtPreset.value = '__custom__';
        }
    }

    resolveDefaultMogrtPath();
    var activeMogrtTrackIndex = parseInt(localStorage.getItem('cfg_mogrt_track'), 10);
    if (isNaN(activeMogrtTrackIndex) || activeMogrtTrackIndex < 0) activeMogrtTrackIndex = 1;
    var enableRazorSplit = (localStorage.getItem('cfg_enable_razor_split') !== 'false');
    var defaultRechunkWords = parseInt(localStorage.getItem('cfg_rechunk_words'), 10) || 12;
    var defaultRechunkLines = parseInt(localStorage.getItem('cfg_rechunk_lines'), 10) || 2;
    var defaultRechunkPause = parseInt(localStorage.getItem('cfg_rechunk_pause'), 10) || 500;

    function syncSettingsToUI() {
        if (settingApiUrl) settingApiUrl.value = API_BASE_URL;
        if (settingAutoImportMode) settingAutoImportMode.value = autoImportMode;
        if (settingMogrtTrack) settingMogrtTrack.value = String(activeMogrtTrackIndex);
        if (inputMogrtPath && savedMogrtPath) inputMogrtPath.value = savedMogrtPath;
        if (settingAutoRazorSplit) settingAutoRazorSplit.checked = enableRazorSplit;
        if (settingDefaultWords) settingDefaultWords.value = defaultRechunkWords;
        if (settingDefaultLines) settingDefaultLines.value = defaultRechunkLines;
        if (settingDefaultPause) settingDefaultPause.value = defaultRechunkPause;
    }
    syncSettingsToUI();

    if (btnBrowseMogrt && inputMogrtFile) {
        btnBrowseMogrt.addEventListener('click', function() {
            inputMogrtFile.value = '';
            inputMogrtFile.click();
        });
        inputMogrtFile.addEventListener('change', function() {
            var file = (this.files && this.files.length > 0) ? this.files[0] : null;
            if (!file) return;
            var chosen = file.path || file.name || '';
            explicitXmlMode = false;
            if (inputMogrtPath) inputMogrtPath.value = chosen;
            if (file.path) {
                savedMogrtPath = file.path;
                localStorage.setItem('cfg_mogrt_path', savedMogrtPath);
                populateMogrtPresetSelect(savedMogrtPath);
            }
        });
    }
    if (selectMogrtPreset) {
        selectMogrtPreset.addEventListener('change', function() {
            var val = selectMogrtPreset.value;
            if (val === '__xml__') {
                explicitXmlMode = true;
                if (inputMogrtPath) inputMogrtPath.value = '';
            } else if (val === '__custom__') {
                if (btnBrowseMogrt) btnBrowseMogrt.click();
            } else if (val) {
                explicitXmlMode = false;
                if (inputMogrtPath) inputMogrtPath.value = val;
                savedMogrtPath = val;
                localStorage.setItem('cfg_mogrt_path', savedMogrtPath);
            }
        });
    }

    function openSettingsModal() {
        syncSettingsToUI();
        if (settingsModal) settingsModal.style.display = 'flex';
    }
    function closeSettingsModal() {
        if (settingsModal) settingsModal.style.display = 'none';
    }

    if (btnSettingsToggle) btnSettingsToggle.addEventListener('click', openSettingsModal);
    if (btnCloseSettingsX) btnCloseSettingsX.addEventListener('click', closeSettingsModal);
    if (btnCancelSettings) btnCancelSettings.addEventListener('click', closeSettingsModal);
    if (btnSaveSettings) {
        btnSaveSettings.addEventListener('click', function() {
            API_BASE_URL = (settingApiUrl.value || 'http://127.0.0.1:8765').trim();
            autoImportMode = settingAutoImportMode.value || 'graphic_track';
            if (settingMogrtTrack) {
                var parsedTrk = parseInt(settingMogrtTrack.value, 10);
                if (!isNaN(parsedTrk) && parsedTrk >= 0) activeMogrtTrackIndex = parsedTrk;
                localStorage.setItem('cfg_mogrt_track', String(activeMogrtTrackIndex));
            }
            enableRazorSplit = settingAutoRazorSplit.checked;
            defaultRechunkWords = parseInt(settingDefaultWords.value, 10) || 12;
            defaultRechunkLines = parseInt(settingDefaultLines.value, 10) || 2;
            defaultRechunkPause = parseInt(settingDefaultPause.value, 10) || 500;
            localStorage.setItem('cfg_api_url', API_BASE_URL);
            localStorage.setItem('auto_caption_import_mode', autoImportMode);
            localStorage.setItem('cfg_enable_razor_split', enableRazorSplit ? 'true' : 'false');
            localStorage.setItem('cfg_rechunk_words', defaultRechunkWords);
            localStorage.setItem('cfg_rechunk_lines', defaultRechunkLines);
            localStorage.setItem('cfg_rechunk_pause', defaultRechunkPause);
            closeSettingsModal();
            setStatus('Đã lưu cấu hình cài đặt hệ thống.');
        });
    }

    function setStatus(text, showUndoBtn) {
        if (statusMsg) statusMsg.textContent = text;
        if (btnQuickUndo) {
            btnQuickUndo.style.display = (showUndoBtn && historyMgr.canUndo()) ? 'inline-block' : 'none';
        }
    }

    function updateControls() {
        if (btnUndo) btnUndo.disabled = !historyMgr.canUndo();
        if (btnRedo) btnRedo.disabled = !historyMgr.canRedo();
        if (btnQuickUndo) btnQuickUndo.style.display = (historyMgr.canUndo() && blocks.length === 0) ? 'inline-block' : 'none';
    }

    function updateBadgesOnly() {
        var cards = blocksView.querySelectorAll('.subtitle-card');
        for (var i = 0; i < cards.length && i < blocks.length; i++) {
            var b = blocks[i];
            var badges = cards[i].querySelectorAll('.time-badge');
            if (badges.length >= 2) {
                badges[0].textContent = window.TimeUtils.msToSrtTime(b.startMs);
                badges[1].textContent = window.TimeUtils.msToSrtTime(b.endMs);
            }
        }
        visualTimeline.setSubtitleBlocks(blocks);
    }

    function splitBlockAtTime(cutTimeMs) {
        if (!blocks || blocks.length === 0) return false;
        var targetIdx = -1;
        for (var i = 0; i < blocks.length; i++) {
            var b = blocks[i];
            if ((b.startMs + 60) <= cutTimeMs && cutTimeMs <= (b.endMs - 60)) {
                targetIdx = i;
                break;
            }
        }
        if (targetIdx === -1) return false;

        var target = blocks[targetIdx];
        var origEnd = target.endMs;
        var totalDur = Math.max(1, origEnd - target.startMs);
        var ratio = Math.max(0.05, Math.min(0.95, (cutTimeMs - target.startMs) / totalDur));

        var fullText = target.text.trim();
        var tokens = fullText.split(/\s+/);
        var part1 = '', part2 = '';
        if (tokens.length >= 2) {
            var splitTokIdx = Math.round(tokens.length * ratio);
            splitTokIdx = Math.max(1, Math.min(tokens.length - 1, splitTokIdx));
            part1 = tokens.slice(0, splitTokIdx).join(' ');
            part2 = tokens.slice(splitTokIdx).join(' ');
        } else {
            var charIdx = Math.max(1, Math.min(fullText.length - 1, Math.round(fullText.length * ratio)));
            part1 = fullText.slice(0, charIdx).trim();
            part2 = fullText.slice(charIdx).trim();
        }

        if (!part1) part1 = '...';
        if (!part2) part2 = '...';

        target.endMs = cutTimeMs;
        target.text = part1;
        var newBlock = {
            id: Date.now() + Math.random(),
            startMs: cutTimeMs + 10,
            endMs: Math.max(cutTimeMs + 110, origEnd),
            text: part2,
            trackIndex: target.trackIndex,
            clipIndex: (target.clipIndex !== undefined) ? target.clipIndex + 1 : undefined
        };
        blocks.splice(targetIdx + 1, 0, newBlock);
        blocks = window.SrtParser.sanitizeBlocks(blocks);
        return true;
    }

    function splitBlock(index) {
        if (index < 0 || index >= blocks.length) return;
        historyMgr.pushSnapshot(blocks);
        var b = blocks[index];
        var fullText = b.text || '';
        var textLen = fullText.length;
        if (textLen === 0) return;

        var cardEl = blocksView.querySelector('.subtitle-card[data-index="' + index + '"]');
        var taEl = cardEl ? cardEl.querySelector('.card-textarea') : null;

        // Khôi phục vị trí con trỏ chuột đã chọn từ dataset hoặc snapshot
        var cursorPos = -1;
        if (cardEl && cardEl.dataset.cursorPos !== undefined) {
            cursorPos = parseInt(cardEl.dataset.cursorPos, 10);
        }
        if (cursorPos < 0 && lastActiveCardIndex === index && lastActiveCursorPos >= 0) {
            cursorPos = lastActiveCursorPos;
        }
        if (cursorPos < 0 && taEl && document.activeElement === taEl) {
            cursorPos = taEl.selectionStart;
        }

        var part1 = '', part2 = '';
        var cutTimeMs = -1;
        var origEnd = b.endMs;
        var durMs = Math.max(100, b.endMs - b.startMs);

        // ƯU TIÊN 1: Cắt chính xác tại vị trí con trỏ văn bản user đã chọn
        if (cursorPos > 0 && cursorPos < textLen) {
            part1 = fullText.slice(0, cursorPos).trim();
            part2 = fullText.slice(cursorPos).trim();
            var ratio = Math.max(0.1, Math.min(0.9, cursorPos / textLen));
            cutTimeMs = Math.round(b.startMs + durMs * ratio);
        } 
        // ƯU TIÊN 2: Cắt theo Playhead Timeline hiện tại nếu đang nằm trong khoảng khối
        else {
            var currentPlayhead = visualTimeline.currentPosMs || 0;
            if (currentPlayhead >= (b.startMs + 80) && currentPlayhead <= (b.endMs - 80)) {
                cutTimeMs = currentPlayhead;
                var pRatio = Math.max(0.1, Math.min(0.9, (cutTimeMs - b.startMs) / durMs));
                var words = fullText.trim().split(/\s+/);
                if (words.length >= 2) {
                    var splitWordIdx = Math.max(1, Math.min(words.length - 1, Math.round(words.length * pRatio)));
                    part1 = words.slice(0, splitWordIdx).join(' ');
                    part2 = words.slice(splitWordIdx).join(' ');
                } else {
                    var midChar = Math.floor(textLen * pRatio);
                    part1 = fullText.slice(0, midChar).trim();
                    part2 = fullText.slice(midChar).trim();
                }
            } 
            // ƯU TIÊN 3: Cắt cân đối 50/50 ở giữa câu
            else {
                cutTimeMs = Math.floor(b.startMs + durMs / 2);
                var allWords = fullText.trim().split(/\s+/);
                if (allWords.length >= 2) {
                    var half = Math.max(1, Math.floor(allWords.length / 2));
                    part1 = allWords.slice(0, half).join(' ');
                    part2 = allWords.slice(half).join(' ');
                } else {
                    var halfChar = Math.floor(textLen / 2);
                    part1 = fullText.slice(0, halfChar).trim();
                    part2 = fullText.slice(halfChar).trim();
                }
            }
        }

        if (!part1) part1 = '...';
        if (!part2) part2 = '...';

        b.endMs = cutTimeMs;
        b.text = part1;

        blocks.splice(index + 1, 0, {
            id: Date.now() + Math.random(),
            startMs: cutTimeMs + 10,
            endMs: Math.max(cutTimeMs + 110, origEnd),
            text: part2,
            trackIndex: b.trackIndex,
            clipIndex: (b.clipIndex !== undefined) ? b.clipIndex + 1 : undefined
        });

        lastActiveCardIndex = -1;
        lastActiveCursorPos = -1;

        blocks = window.SrtParser.sanitizeBlocks(blocks);
        syncMasterAnchorsFromBlocks();
        renderUI();

        bridge.jumpToTimeline(cutTimeMs);
        bridge.razorAtSeconds((cutTimeMs / 1000.0).toFixed(3));
        setStatus('Đã tách khối #' + (index + 1) + ' tại vị trí lựa chọn (' + window.TimeUtils.msToSrtTime(cutTimeMs) + ').', true);
    }

    function mergeBlockWithNext(index) {
        if (index >= blocks.length - 1) return;
        historyMgr.pushSnapshot(blocks);
        var cur = blocks[index];
        var nxt = blocks[index + 1];
        cur.endMs = Math.max(cur.endMs, nxt.endMs);
        cur.text = (cur.text.trim() + ' ' + nxt.text.trim()).trim();
        blocks.splice(index + 1, 1);
        blocks = window.SrtParser.sanitizeBlocks(blocks);
        syncMasterAnchorsFromBlocks();
        renderUI();
        setStatus('Đã gộp khối #' + (index + 1) + ' và #' + (index + 2), true);
    }

    function deleteBlock(index) {
        historyMgr.pushSnapshot(blocks);
        var removed = blocks[index];
        blocks.splice(index, 1);
        if (removed && removed.trackType === 'video' && removed.trackIndex !== undefined && removed.clipIndex !== undefined) {
            bridge.deleteMogrtClip(removed.trackIndex, removed.clipIndex);
            for (var k = 0; k < blocks.length; k++) {
                if (blocks[k].trackType === 'video' && blocks[k].trackIndex === removed.trackIndex && blocks[k].clipIndex > removed.clipIndex) {
                    blocks[k].clipIndex--;
                }
            }
            refreshMogrtFingerprintSoon(removed.trackIndex);
        }
        blocks = window.SrtParser.sanitizeBlocks(blocks);
        syncMasterAnchorsFromBlocks();
        renderUI();
        setStatus('Đã xóa khối #' + (index + 1), true);
    }

    function renderUI() {
        if (blocks.length === 0) {
            emptyView.style.display = 'flex';
            statsMsg.textContent = '0 khối | 00:00';
            blocksView.querySelectorAll('.subtitle-card').forEach(function(el) { el.remove(); });
            visualTimeline.setSubtitleBlocks([]);
            updateControls();
            return;
        }
        emptyView.style.display = 'none';

        var totalDurSec = blocks[blocks.length - 1].endMs / 1000;
        var mins = Math.floor(totalDurSec / 60);
        var secs = Math.floor(totalDurSec % 60);
        var pad = function(n) { return (n < 10 ? '0' : '') + n; };
        statsMsg.textContent = blocks.length + ' khối | ' + pad(mins) + ':' + pad(secs);

        visualTimeline.setSubtitleBlocks(blocks);
        var effectiveTimelineDur = Math.max(visualTimeline.trackDurationMs || 0, blocks[blocks.length - 1].endMs);
        visualTimeline.setDuration(effectiveTimelineDur);

        blocksView.style.display = 'flex';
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
            startBadge.textContent = window.TimeUtils.msToSrtTime(b.startMs);
            startBadge.title = 'Kéo: Chỉnh mốc In | Nhấp: Playhead';
            attachScrub(startBadge, index, false);
            timeGroup.appendChild(startBadge);

            var arrow = document.createElement('span');
            arrow.className = 'time-arrow';
            arrow.textContent = '→';
            timeGroup.appendChild(arrow);

            var endBadge = document.createElement('span');
            endBadge.className = 'time-badge';
            endBadge.textContent = window.TimeUtils.msToSrtTime(b.endMs);
            endBadge.title = 'Kéo: Chỉnh mốc Out | Nhấp: Playhead';
            attachScrub(endBadge, index, true);
            timeGroup.appendChild(endBadge);

            header.appendChild(timeGroup);

            var tools = document.createElement('div');
            tools.className = 'card-tools';

            tools.appendChild(createBtn('Playhead', '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>', function() {
                bridge.jumpToTimeline(b.startMs);
            }));
            
            // Nút Tách khối: Ghi nhận vị trí con trỏ chuột trước khi blur textarea
            var btnSplit = createBtn('Tách khối', '<svg viewBox="0 0 24 24"><path d="M9.64 7.64c.23-.5.36-1.05.36-1.64 0-2.21-1.79-4-4-4S2 3.79 2 6s1.79 4 4 4c.59 0 1.14-.13 1.64-.36L10 12l-2.36 2.36C7.14 14.13 6.59 14 6 14c-2.21 0-4 1.79-4 4s1.79 4 4 4 4-1.79 4-4c0-.59-.13-1.14-.36-1.64L12 14l7 7h3v-1L9.64 7.64zM6 8c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2zm0 12c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2zm6-7.5c-.28 0-.5-.22-.5-.5s.22-.5.5-.5.5.22.5.5-.22.5-.5.5zM19 3l-6 6 2 2 7-7V3h-3z"/></svg>', function() {
                splitBlock(index);
            });
            btnSplit.addEventListener('mousedown', function(e) {
                e.preventDefault();
                var currentTa = card.querySelector('.card-textarea');
                if (currentTa && currentTa.selectionStart !== undefined) {
                    lastActiveCardIndex = index;
                    lastActiveCursorPos = currentTa.selectionStart;
                    card.dataset.cursorPos = currentTa.selectionStart;
                }
            });
            tools.appendChild(btnSplit);

            if (index < blocks.length - 1) {
                tools.appendChild(createBtn('Gộp khối', '<svg viewBox="0 0 24 24"><path d="M17 20.41L18.41 19 15 15.59 13.59 17 17 20.41zM7.5 8H11v5.59L5.59 19 7 20.41l6-6V8h3.5L12 3.5 7.5 8z"/></svg>', function() {
                    mergeBlockWithNext(index);
                }));
            }
            tools.appendChild(createBtn('Xóa khối', '<svg viewBox="0 0 24 24"><path d="M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"/></svg>', function() {
                deleteBlock(index);
            }));

            header.appendChild(tools);
            card.appendChild(header);

            var ta = document.createElement('textarea');
            ta.className = 'card-textarea';
            ta.value = b.text;

            // Theo dõi vị trí con trỏ chuột tức thời khi người dùng tương tác
            function updateCursorTrack() {
                lastActiveCardIndex = index;
                lastActiveCursorPos = ta.selectionStart;
                card.dataset.cursorPos = ta.selectionStart;
            }
            ta.addEventListener('keyup', updateCursorTrack);
            ta.addEventListener('mouseup', updateCursorTrack);
            ta.addEventListener('click', updateCursorTrack);
            ta.addEventListener('select', updateCursorTrack);
            ta.addEventListener('focus', updateCursorTrack);

            // Phím tắt Ctrl + Enter trong ô nhập liệu: Tách khối tức thì tại con trỏ
            ta.addEventListener('keydown', function(evt) {
                if ((evt.ctrlKey || evt.metaKey) && evt.key === 'Enter') {
                    evt.preventDefault();
                    updateCursorTrack();
                    splitBlock(index);
                }
            });

            var textPushTimer = null;
            ta.addEventListener('input', function() {
                b.text = ta.value;
                updateCursorTrack();
                var tIdx = (b.trackIndex !== undefined) ? b.trackIndex : (isMogrtBound ? activeMogrtTrackIndex : undefined);
                var cIdx = (b.clipIndex !== undefined) ? b.clipIndex : (isMogrtBound ? index : undefined);
                var tType = b.trackType || 'video';
                if (tIdx !== undefined && cIdx !== undefined) {
                    clearTimeout(textPushTimer);
                    textPushTimer = setTimeout(function() {
                        bridge.updateClipTextDirectly(tIdx, cIdx, b.text, tType, b.startMs);
                        if (tType === 'video') {
                            refreshMogrtFingerprintSoon(tIdx);
                        }
                    }, 120);
                }
            });
            ta.addEventListener('change', function() {
                syncMasterAnchorsFromBlocks();
                historyMgr.pushSnapshot(blocks);
            });
            card.appendChild(ta);
            blocksView.appendChild(card);
        });
        updateControls();
    }

    function createBtn(title, svg, onClick) {
        var btn = document.createElement('button');
        btn.className = 'btn-card';
        btn.title = title;
        btn.innerHTML = svg;
        btn.addEventListener('click', function(e) { e.stopPropagation(); onClick(); });
        return btn;
    }

    function attachScrub(badgeEl, blockIndex, isEnd) {
        badgeEl.addEventListener('mousedown', function(e) {
            e.preventDefault();
            e.stopPropagation();
            var startX = e.clientX;
            var isShift = e.shiftKey;
            var initBlocks = JSON.parse(JSON.stringify(blocks));
            badgeEl.classList.add('scrubbing');
            document.body.style.cursor = 'ew-resize';
            var moved = false;
            var MIN_DUR = 60;

            function onMove(me) {
                isUserInteracting = true; // [QUAN TRỌNG]: Tạm dừng đồng bộ ngược từ Timeline khi người dùng đang kéo chuột
                var deltaMs = (me.clientX - startX) * 40;
                if (Math.abs(deltaMs) > 8) moved = true;
                if (deltaMs === 0) return;

                if (isShift) {
                    for (var k = 0; k < blocks.length; k++) {
                        if (isEnd) {
                            var minOutAll = blocks[k].startMs + MIN_DUR;
                            var maxOutAll = (k < blocks.length - 1) ? blocks[k + 1].startMs : Infinity;
                            blocks[k].endMs = Math.max(minOutAll, Math.min(maxOutAll, initBlocks[k].endMs + deltaMs));
                        } else {
                            var minInAll = (k > 0) ? blocks[k - 1].endMs : 0;
                            var maxInAll = blocks[k].endMs - MIN_DUR;
                            blocks[k].startMs = Math.max(minInAll, Math.min(maxInAll, initBlocks[k].startMs + deltaMs));
                        }
                    }
                } else {
                    var b = blocks[blockIndex];
                    var initB = initBlocks[blockIndex];
                    if (isEnd) {
                        var minOut = b.startMs + MIN_DUR;
                        var maxOut = (blockIndex < blocks.length - 1) ? blocks[blockIndex + 1].startMs : Infinity;
                        b.endMs = Math.max(minOut, Math.min(maxOut, initB.endMs + deltaMs));
                    } else {
                        var minIn = (blockIndex > 0) ? blocks[blockIndex - 1].endMs : 0;
                        var maxIn = b.endMs - MIN_DUR;
                        b.startMs = Math.max(minIn, Math.min(maxIn, initB.startMs + deltaMs));
                    }
                }
                updateBadgesOnly();
            }

            function onUp() {
                document.removeEventListener('mousemove', onMove);
                document.removeEventListener('mouseup', onUp);
                badgeEl.classList.remove('scrubbing');
                document.body.style.cursor = '';
                if (moved) {
                    historyMgr.pushSnapshot(blocks);
                    renderUI();
                    var activeB = blocks[blockIndex];
                    var tIdx = (activeB.trackIndex !== undefined) ? activeB.trackIndex : (isMogrtBound ? activeMogrtTrackIndex : undefined);
                    var cIdx = (activeB.clipIndex !== undefined) ? activeB.clipIndex : (isMogrtBound ? blockIndex : undefined);
                    var tType = activeB.trackType || (isMogrtBound ? 'video' : 'caption');
                    if (tIdx !== undefined && cIdx !== undefined) {
                        bridge.updateClipTimingDirectly(tIdx, cIdx, activeB.startMs, activeB.endMs, tType);
                        if (tType === 'video') refreshMogrtFingerprintSoon(tIdx);
                    }
                } else {
                    bridge.jumpToTimeline(isEnd ? blocks[blockIndex].endMs : blocks[blockIndex].startMs);
                }
                setTimeout(function() { isUserInteracting = false; }, 300);
            }
            document.addEventListener('mousemove', onMove);
            document.addEventListener('mouseup', onUp);
        });
    }

    visualTimeline.onSeek = function(timeMs) {
        bridge.jumpToTimeline(timeMs);
    };
    visualTimeline.onZoomChange = function(level) {
        if (btnZoomReset) {
            btnZoomReset.textContent = (level <= 1.05) ? '1x' : (level.toFixed(1) + 'x');
        }
    };

    if (btnZoomIn) {
        btnZoomIn.addEventListener('click', function() { visualTimeline.zoomIn(); });
    }
    if (btnZoomOut) {
        btnZoomOut.addEventListener('click', function() { visualTimeline.zoomOut(); });
    }
    if (btnZoomReset) {
        btnZoomReset.addEventListener('click', function() { visualTimeline.resetZoom(); });
    }
    visualTimeline.onBlockSelect = function(index) {
        var card = blocksView.querySelector('.subtitle-card[data-index="' + index + '"]');
        if (card) {
            card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            card.classList.add('active');
            setTimeout(function() { card.classList.remove('active'); }, 1200);
        }
    };
    visualTimeline.onBlockTimingChange = function(index, sMs, eMs) {
        historyMgr.pushSnapshot(blocks);
        syncMasterAnchorsFromBlocks();
        renderUI();
        var activeB = blocks[index];
        var tIdx = (activeB.trackIndex !== undefined) ? activeB.trackIndex : (isMogrtBound ? activeMogrtTrackIndex : undefined);
        var cIdx = (activeB.clipIndex !== undefined) ? activeB.clipIndex : (isMogrtBound ? index : undefined);
        var tType = activeB.trackType || (isMogrtBound ? 'video' : 'caption');
        if (tIdx !== undefined && cIdx !== undefined) {
            bridge.updateClipTimingDirectly(tIdx, cIdx, sMs, eMs, tType);
            if (tType === 'video') refreshMogrtFingerprintSoon(tIdx);
        }
    };

    function fetchTimelineWaveform(targetInfo) {
        if (!targetInfo || !targetInfo.clips || targetInfo.clips.length === 0) {
            hasWaveformPeaks = false;
            visualTimeline.setWaveformData([]);
            return;
        }
        if (isBackendOnline) {
            fetch(API_BASE_URL + '/api/timeline-waveform', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ clips: targetInfo.clips, sequence_duration_sec: targetInfo.sequenceDurationSec })
            })
            .then(function(r) { return r.json(); })
            .then(function(d) {
                if (d && d.success && d.peaks) {
                    hasWaveformPeaks = true;
                    visualTimeline.trackDurationMs = d.duration_ms;
                    visualTimeline.durationMs = d.duration_ms;
                    visualTimeline.setWaveformData(d.peaks);
                } else {
                    hasWaveformPeaks = false;
                    visualTimeline.loadClips(targetInfo.clips, targetInfo.sequenceDurationSec);
                }
            })
            .catch(function() {
                hasWaveformPeaks = false;
                visualTimeline.loadClips(targetInfo.clips, targetInfo.sequenceDurationSec);
            });
        } else {
            hasWaveformPeaks = false;
            visualTimeline.loadClips(targetInfo.clips, targetInfo.sequenceDurationSec);
        }
    }

    var loadClipDebounceTimer = null;
    function loadTargetClipInfo() {
        clearTimeout(loadClipDebounceTimer);
        loadClipDebounceTimer = setTimeout(function() {
            var srcId = selectAudioSource.value || 'track_0';
            bridge.getClipInfo(srcId, function(res) {
                if (res && res.success && res.clips && res.clips.length > 0) {
                    currentTargetInfo = res;
                    var firstClip = res.clips[0];
                    setStatus('Audio: ' + firstClip.name + (res.count > 1 ? ' (+' + (res.count - 1) + ' clips)' : ''));
                    fetchTimelineWaveform(res);
                    if (blocks.length === 0) {
                        checkAutoMatchSidecarSrt(res.clips);
                    } else if (masterAnchoredBlocks.length === 0 && window.TimelineSync) {
                        refreshBlockAnchors();
                    }
                } else {
                    currentTargetInfo = null;
                    hasWaveformPeaks = false;
                    visualTimeline.setWaveformData([]);
                    hideSuggestBanner();
                }
            });
        }, 150);
    }

    function buildRealtimeMogrtFpFromBlocks(vIdx, list) {
        if (!list || list.length === 0) return '';
        var parts = [];
        for (var i = 0; i < list.length; i++) {
            parts.push(Math.round(list[i].startMs || 0) + '_' + Math.round(list[i].endMs || 0));
        }
        return 'v' + vIdx + ':' + list.length + '|' + parts.join(',');
    }

    function refreshMogrtFingerprintSoon(vTrackIdx) {
        lastRealtimeMogrtFp = buildRealtimeMogrtFpFromBlocks(vTrackIdx, blocks);
        if (!csInterface) return;
        setTimeout(function() {
            bridge.getMogrtTrackFingerprint(vTrackIdx, function(fp) {
                if (fp) lastKnownMogrtFingerprint = fp;
            });
        }, 120);
    }

    function rebindBlocksFromMogrtTrack(vTrackIdx, onDone) {
        bridge.extractMogrtFromVideoTrack(vTrackIdx, function(ext) {
            if (ext && ext.success && ext.blocks && ext.blocks.length > 0) {
                ext.blocks.forEach(function(b) {
                    b.text = b.encodedText ? decodeURIComponent(b.encodedText) : (b.text || '');
                });
                blocks = window.SrtParser.sanitizeBlocks(ext.blocks);
                originalBlocks = JSON.parse(JSON.stringify(blocks));
                isMogrtBound = true;
                activeMogrtTrackIndex = vTrackIdx;
                lastRealtimeMogrtFp = buildRealtimeMogrtFpFromBlocks(vTrackIdx, blocks);
                refreshBlockAnchors();
                renderUI();
                bridge.getMogrtTrackFingerprint(vTrackIdx, function(fp) {
                    lastKnownMogrtFingerprint = fp || '';
                    if (onDone) onDone(true);
                });
                return;
            }
            if (onDone) onDone(false);
        });
    }

    // 1. NHẬP PHỤ ĐỀ TỪ TIMELINE (ƯU TIÊN MOGRT VIDEO TRACK ĐỂ ĐỒNG BỘ 2 CHIỀU, FALLBACK NATIVE CAPTION)
    if (btnImportSequence) {
        btnImportSequence.addEventListener('click', function() {
            setStatus('Đang đọc phụ đề MOGRT từ Track V' + (activeMogrtTrackIndex + 1) + '...');
            bridge.extractMogrtFromVideoTrack(activeMogrtTrackIndex, function(mRes) {
                if (mRes && mRes.success && mRes.blocks && mRes.blocks.length > 0) {
                    mRes.blocks.forEach(function(b) {
                        b.text = b.encodedText ? decodeURIComponent(b.encodedText) : (b.text || '');
                    });
                    historyMgr.pushSnapshot(blocks);
                    blocks = window.SrtParser.sanitizeBlocks(mRes.blocks);
                    originalBlocks = JSON.parse(JSON.stringify(blocks));
                    currentSrtPath = null;
                    currentSrtName = '';
                    isMogrtBound = true;
                    hideSuggestBanner();
                    updateSrtSourceBadge();
                    refreshBlockAnchors();
                    renderUI();
                    bridge.getMogrtTrackFingerprint(activeMogrtTrackIndex, function(fp) {
                        lastKnownMogrtFingerprint = fp || '';
                    });
                    setStatus('Đã nạp ' + blocks.length + ' khối MOGRT từ Track V' + (activeMogrtTrackIndex + 1) + ' (Đồng bộ 2 chiều đang bật)!', true);
                    return;
                }
                setStatus('Chưa thấy MOGRT trên V' + (activeMogrtTrackIndex + 1) + ', đang kiểm tra Native Caption Track...');
                bridge.extractCaptions('video_0', function(res) {
                    if (res && res.success && res.blocks && res.blocks.length > 0) {
                        if (res.isEncoded) {
                            res.blocks.forEach(function(b) {
                                b.text = b.encodedText ? decodeURIComponent(b.encodedText) : (b.text || '');
                            });
                        }
                        historyMgr.pushSnapshot(blocks);
                        blocks = res.blocks;
                        originalBlocks = JSON.parse(JSON.stringify(blocks));
                        isMogrtBound = false;
                        renderUI();
                        var logInfo = res.probeLog ? (' [' + res.probeLog + ']') : '';
                        setStatus('Thành công! Đã nạp ' + blocks.length + ' khối Native Caption' + logInfo + '!');
                    } else {
                        var diagMsg = (res && res.detectedAPIs) ? (' | APIs tìm thấy: ' + res.detectedAPIs) : '';
                        var pLog = (res && res.probeLog) ? (' (' + res.probeLog + ')') : '';
                        var errText = (res && res.error) ? res.error : 'Không tìm thấy phụ đề trên MOGRT hay Caption Track';
                        setStatus(errText + pLog + diagMsg);
                    }
                });
            });
        });
    }

    // 2. TOGGLE DROPDOWN ÁP DỤNG VÀO TIMELINE
    if (btnApplyTimeline) {
        btnApplyTimeline.addEventListener('click', function(e) {
            e.stopPropagation();
            applyDropdown.classList.toggle('show');
        });
    }
    document.addEventListener('click', function(e) {
        if (applyDropdown && !applyDropdown.contains(e.target)) {
            applyDropdown.classList.remove('show');
        }
    });

    /**
     * Hàm thực thi đưa phụ đề vào Timeline Premiere Pro theo loại chỉ định
     */
    function executeApplyCaptionToTimeline(mode, onFinished) {
        if (blocks.length === 0) {
            if (onFinished) onFinished({ success: false, error: 'Kịch bản trống' });
            return;
        }
        if (typeof require === 'undefined') return;
        var fs = require('fs');
        var os = require('os');
        var path = require('path');

        if (mode === 'native_caption') {
            var srtPayload = window.SrtParser.buildSrtText(blocks);
            var tempSrtPath = path.join(os.tmpdir(), 'Premiere_Caption_' + Date.now() + '.srt');
            try {
                fs.writeFileSync(tempSrtPath, srtPayload, 'utf8');
            } catch (err) {
                setStatus('Lỗi ghi file SRT: ' + err.message);
                if (onFinished) onFinished({ success: false, error: err.message });
                return;
            }
            bridge.importSrtToCaptionTrack(tempSrtPath, function(res) {
                if (res && res.success) {
                    setStatus('Thành công: Đã tạo Native Caption Track trên Timeline!');
                } else {
                    setStatus('Lỗi gắn Caption Track: ' + ((res && res.error) ? res.error : ''));
                }
                if (onFinished) onFinished(res);
            });
        } else if (mode === 'graphic_track') {
            var targetVIdx = activeMogrtTrackIndex;
            var selectedVal = modalSelectVideoTrack ? modalSelectVideoTrack.value : ('video_' + activeMogrtTrackIndex);
            if (selectedVal && selectedVal.indexOf('video_') === 0) {
                var parsedIdx = parseInt(selectedVal.split('_')[1], 10);
                if (!isNaN(parsedIdx) && parsedIdx >= 0) targetVIdx = parsedIdx;
            }
            var mogrtPath = '';
            if (!explicitXmlMode) {
                mogrtPath = (inputMogrtPath && inputMogrtPath.value) ? inputMogrtPath.value.trim() : resolveDefaultMogrtPath();
            }
            var clearExisting = chkMogrtClearTrack ? chkMogrtClearTrack.checked : true;

            if (mogrtPath) {
                savedMogrtPath = mogrtPath;
                localStorage.setItem('cfg_mogrt_path', savedMogrtPath);
                setStatus('Đang gắn ' + blocks.length + ' MOGRT clips lên Track V' + (targetVIdx + 1) + '...');
                bridge.importMogrtSubtitles(mogrtPath, blocks, targetVIdx, clearExisting, function(res) {
                    if (res && res.success) {
                        rebindBlocksFromMogrtTrack(targetVIdx, function() {
                            setStatus('Thành công: Đã gắn ' + res.count + ' MOGRT lên Track V' + (targetVIdx + 1) + ' (Đồng bộ 2 chiều đang bật)!');
                            if (onFinished) onFinished(res);
                        });
                    } else {
                        setStatus('Lỗi gắn MOGRT: ' + ((res && res.error) ? res.error : ''));
                        if (onFinished) onFinished(res);
                    }
                });
                return;
            }

            bridge.getSequenceSettings(function(settings) {
                var xmlContent = bridge.buildFcpXmlForGraphicSubtitles(blocks, settings.fps, settings.width, settings.height);
                var tempXmlPath = path.join(os.tmpdir(), 'GraphicSubtitles_' + Date.now() + '.xml');
                try {
                    fs.writeFileSync(tempXmlPath, xmlContent, 'utf8');
                } catch (writeErr) {
                    setStatus('Lỗi ghi XML: ' + writeErr.message);
                    if (onFinished) onFinished({ success: false, error: writeErr.message });
                    return;
                }
                bridge.importGraphicXml(tempXmlPath, targetVIdx, function(res) {
                    if (res && res.success) {
                        rebindBlocksFromMogrtTrack(targetVIdx, function() {
                            setStatus('Thành công: Đã chèn Graphic Clips lên Track V' + (targetVIdx + 1) + '!');
                            if (onFinished) onFinished(res);
                        });
                    } else {
                        setStatus('Lỗi gắn Graphic Clips: ' + ((res && res.error) ? res.error : ''));
                        if (onFinished) onFinished(res);
                    }
                });
            });
        }
    }

    // 2A. Nút thủ công: Native Caption Track
    if (actApplyCaptionTrack) {
        actApplyCaptionTrack.addEventListener('click', function() {
            applyDropdown.classList.remove('show');
            executeApplyCaptionToTimeline('native_caption');
        });
    }

    // 2B. Nút thủ công: Graphic Text Track
    if (actApplyGraphicTrack) {
        actApplyGraphicTrack.addEventListener('click', function() {
            applyDropdown.classList.remove('show');
            if (blocks.length === 0) { setStatus('Kịch bản đang trống!'); return; }
            bridge.scanVideoTracks(function(vTracks) {
                if (modalSelectVideoTrack) {
                    modalSelectVideoTrack.innerHTML = '';
                    if (!vTracks || vTracks.length === 0) {
                        modalSelectVideoTrack.innerHTML = '<option value="video_1">Track V2 (Mặc định)</option><option value="video_0">Track V1</option>';
                    } else {
                        vTracks.forEach(function(vt) {
                            var opt = document.createElement('option');
                            opt.value = vt.id;
                            opt.textContent = vt.label;
                            modalSelectVideoTrack.appendChild(opt);
                        });
                        var prefId = 'video_' + activeMogrtTrackIndex;
                        if (modalSelectVideoTrack.querySelector('option[value="' + prefId + '"]')) {
                            modalSelectVideoTrack.value = prefId;
                        } else if (vTracks.length > 1) {
                            modalSelectVideoTrack.value = 'video_1';
                        }
                    }
                }
                var effMogrt = explicitXmlMode ? '' : ((inputMogrtPath && inputMogrtPath.value) ? inputMogrtPath.value.trim() : resolveDefaultMogrtPath());
                if (inputMogrtPath && effMogrt && !inputMogrtPath.value) {
                    inputMogrtPath.value = effMogrt;
                }
                populateMogrtPresetSelect(effMogrt);
                if (graphicTrackModal) graphicTrackModal.style.display = 'flex';
            });
        });
    }

    if (btnCancelGraphicModal) {
        btnCancelGraphicModal.addEventListener('click', function() {
            if (graphicTrackModal) graphicTrackModal.style.display = 'none';
        });
    }

    if (btnConfirmGraphicModal) {
        btnConfirmGraphicModal.addEventListener('click', function() {
            if (graphicTrackModal) graphicTrackModal.style.display = 'none';
            executeApplyCaptionToTimeline('graphic_track');
        });
    }

    // 3. QUÉT VÀ NẠP NGUỒN ÂM THANH TRACK THỰC TẾ
    function refreshAudioTracksOnly() {
        bridge.scanAudioSources(function(srcs) {
            selectAudioSource.innerHTML = '';
            if (!srcs || srcs.length === 0) {
                var opt = document.createElement('option');
                opt.value = '';
                opt.textContent = 'Chưa mở Sequence';
                selectAudioSource.appendChild(opt);
                return;
            }
            srcs.forEach(function(s) {
                var o = document.createElement('option');
                o.value = s.id;
                o.textContent = s.label;
                selectAudioSource.appendChild(o);
            });
            loadTargetClipInfo();
        });
    }

    if (btnRefreshSources) btnRefreshSources.addEventListener('click', function() {
        refreshAudioTracksOnly();
        setStatus('Đã làm tươi danh sách Audio Track.');
    });
    if (selectAudioSource) selectAudioSource.addEventListener('change', loadTargetClipInfo);

    // State lưu trữ mốc In/Out Sequence được đồng bộ từ Premiere
    var currentSequenceInOut = { hasInOut: false, inMs: -1, outMs: -1 };

    function updateCutModalConstraints() {
        var doCutIn = chkCutIn ? chkCutIn.checked : true;
        var doCutOut = chkCutOut ? chkCutOut.checked : true;
        var doCutMerged = chkCutMerged ? chkCutMerged.checked : true;
        var doCloseGaps = chkCloseGaps ? chkCloseGaps.checked : false;

        // Ràng buộc 1: Gray-out ô padding tương ứng nếu không cắt In/Out
        if (inputCutPadIn) {
            inputCutPadIn.disabled = !doCutIn;
            inputCutPadIn.style.opacity = doCutIn ? '1.0' : '0.4';
        }
        if (inputCutPadOut) {
            inputCutPadOut.disabled = !doCutOut;
            inputCutPadOut.style.opacity = doCutOut ? '1.0' : '0.4';
        }

        // Ràng buộc 2: Kiểm tra số lượng khối phụ đề trong phạm vi
        var effectiveInMs = -1;
        var effectiveOutMs = -1;
        if (currentSequenceInOut.hasInOut) {
            effectiveInMs = currentSequenceInOut.inMs;
            effectiveOutMs = currentSequenceInOut.outMs;
        } else if (visualTimeline && visualTimeline.inPointMs >= 0 && visualTimeline.outPointMs > visualTimeline.inPointMs) {
            effectiveInMs = visualTimeline.inPointMs;
            effectiveOutMs = visualTimeline.outPointMs;
        }

        var countInScope = 0;
        if (effectiveInMs >= 0 && effectiveOutMs > effectiveInMs) {
            for (var bi = 0; bi < blocks.length; bi++) {
                if (blocks[bi].startMs >= effectiveInMs && blocks[bi].endMs <= effectiveOutMs) countInScope++;
            }
        } else {
            countInScope = blocks.length;
        }

        // Ràng buộc 3: Gray-out Nút Thực hiện cắt nếu không hợp lệ
        var hasAnyAction = (doCutIn || doCutOut || doCutMerged || doCloseGaps);
        var canExecute = (blocks.length > 0 && hasAnyAction && countInScope > 0);

        if (btnConfirmCutAction) {
            btnConfirmCutAction.disabled = !canExecute;
            btnConfirmCutAction.style.opacity = canExecute ? '1.0' : '0.4';
            btnConfirmCutAction.style.cursor = canExecute ? 'pointer' : 'not-allowed';
            if (!hasAnyAction) {
                btnConfirmCutAction.title = 'Vui lòng chọn ít nhất một vị trí cắt hoặc bật Khép khoảng trống';
            } else if (countInScope === 0) {
                btnConfirmCutAction.title = 'Không có khối phụ đề nào trong vùng In/Out hiện tại';
            } else {
                btnConfirmCutAction.title = 'Thực hiện cắt ' + countInScope + ' khối';
            }
        }

        // Cập nhật banner thông tin phạm vi
        if (cutScopeText) {
            if (effectiveInMs >= 0 && effectiveOutMs > effectiveInMs) {
                cutScopeText.textContent = 'Vùng In-Out [' + window.TimeUtils.msToSrtTime(effectiveInMs) + ' → ' + window.TimeUtils.msToSrtTime(effectiveOutMs) + '] (' + countInScope + ' khối)';
                cutScopeText.style.color = '#8cb8ff';
            } else {
                cutScopeText.textContent = 'Toàn bộ Sequence (' + blocks.length + ' khối)';
                cutScopeText.style.color = '#e0e0e0';
            }
        }
    }

    if (chkCutIn) chkCutIn.addEventListener('change', updateCutModalConstraints);
    if (chkCutOut) chkCutOut.addEventListener('change', updateCutModalConstraints);
    if (chkCutMerged) chkCutMerged.addEventListener('change', updateCutModalConstraints);
    if (chkCloseGaps) chkCloseGaps.addEventListener('change', updateCutModalConstraints);

    // 5. CẮT CLIP TIMELINE THEO PHỤ ĐỀ (TEXT-BASED RAZOR CUT ENGINE)
    function openCutModal() {
        if (!blocks || blocks.length === 0) {
            setStatus('Chưa có khối phụ đề nào để áp dụng cắt!');
            return;
        }

        // Truy vấn In/Out trực tiếp từ Sequence của Premiere Pro để bám sát hệ thống
        bridge.getSequenceInOutRange(function(inOutRes) {
            currentSequenceInOut = inOutRes || { hasInOut: false };
            updateCutModalConstraints();
        });

        // Tự động làm tươi danh sách Video Track thực tế của Sequence khi mở Modal
        if (selectCutSpecificVTrack) {
            bridge.scanVideoTracks(function(vTracks) {
                if (vTracks && vTracks.length > 0) {
                    selectCutSpecificVTrack.innerHTML = '';
                    vTracks.forEach(function(vt, idx) {
                        var opt = document.createElement('option');
                        opt.value = idx;
                        opt.textContent = vt.label;
                        selectCutSpecificVTrack.appendChild(opt);
                    });
                }
            });
        }
        if (cutTimelineModal) cutTimelineModal.style.display = 'flex';
        updateCutModalConstraints();
    }
    function closeCutModal() {
        if (cutTimelineModal) cutTimelineModal.style.display = 'none';
    }

    if (btnCutAction) btnCutAction.addEventListener('click', openCutModal);

    if (btnCloseCutModalX) btnCloseCutModalX.addEventListener('click', closeCutModal);
    if (btnCancelCutModal) btnCancelCutModal.addEventListener('click', closeCutModal);

    if (btnConfirmCutAction) {
        btnConfirmCutAction.addEventListener('click', function() {
            closeCutModal();
            if (!blocks || blocks.length === 0) return;

            var doCutIn = chkCutIn ? chkCutIn.checked : true;
            var doCutOut = chkCutOut ? chkCutOut.checked : true;
            var doCutMerged = chkCutMerged ? chkCutMerged.checked : true;
            var doCloseGaps = chkCloseGaps ? chkCloseGaps.checked : false;

            if (!doCutIn && !doCutOut && !doCutMerged && !doCloseGaps) {
                setStatus('Vui lòng chọn ít nhất một vị trí cắt hoặc bật Khép khoảng trống.');
                return;
            }

            var padInMs = inputCutPadIn ? Math.max(0, parseInt(inputCutPadIn.value, 10) || 0) : 0;
            var padOutMs = inputCutPadOut ? Math.max(0, parseInt(inputCutPadOut.value, 10) || 0) : 0;

            var targetBlocks = blocks.slice();
            targetBlocks.sort(function(a, b) { return a.startMs - b.startMs; });

            // [TỰ ĐỘNG BÁM PHẠM VI IN/OUT NATIVE HỆ THỐNG]: Ưu tiên In/Out Sequence Premiere, fallback Visual In/Out
            var inPointMs = -1;
            var outPointMs = -1;
            if (currentSequenceInOut && currentSequenceInOut.hasInOut) {
                inPointMs = currentSequenceInOut.inMs;
                outPointMs = currentSequenceInOut.outMs;
            } else if (visualTimeline && visualTimeline.inPointMs >= 0 && visualTimeline.outPointMs > visualTimeline.inPointMs) {
                inPointMs = visualTimeline.inPointMs;
                outPointMs = visualTimeline.outPointMs;
            }
            var hasInOutConstraint = (inPointMs >= 0 && outPointMs > inPointMs);

            if (hasInOutConstraint) {
                targetBlocks = targetBlocks.filter(function(b) {
                    return b.startMs >= inPointMs && b.endMs <= outPointMs;
                });
            }

            if (targetBlocks.length === 0) {
                setStatus('Không có khối phụ đề nào trong phạm vi đã chọn.');
                return;
            }

            bridge.getSequenceSettings(function(seqSettings) {
                var fps = (seqSettings && seqSettings.fps) ? seqSettings.fps : 25;

                var targetTrackMode = selectCutTargetTracks ? selectCutTargetTracks.value : 'auto_linked';
                var specificVIdx = selectCutSpecificVTrack ? parseInt(selectCutSpecificVTrack.value, 10) || 0 : 0;
                var activeAudioSource = selectAudioSource ? selectAudioSource.value : 'track_0';
                var activeClips = (currentTargetInfo && currentTargetInfo.clips) ? currentTargetInfo.clips : [];

                // Luật chia đoạn giống tab Dựng phim (js/cut_plan.js): Khép khoảng trống = "Xóa khoảng lặng" bên app
                var pacing = selectCutPacing ? selectCutPacing.value : 'always';
                var pacingMin = Math.max(1, parseInt(inputCutPacingMin.value, 10) || 1);
                var chunks = CutPlan.planCutChunks(targetBlocks, {
                    fps: fps,
                    padInMs: padInMs,
                    padOutMs: padOutMs,
                    removeSilence: doCloseGaps,
                    pacing: pacing,
                    pacingExact: Math.max(1, parseInt(inputCutPacingExact.value, 10) || 1),
                    pacingMin: pacingMin,
                    pacingMax: Math.max(pacingMin, parseInt(inputCutPacingMax.value, 10) || pacingMin)
                });
                var plan = CutPlan.planCutPoints(chunks, { cutIn: doCutIn, cutOut: doCutOut, cutMerged: doCutMerged });
                function frameToSec(f) { return parseFloat((f / fps).toFixed(3)); }
                var cleanCuts = plan.cutFrames.map(frameToSec).filter(function(s) { return s > 0.04; });

                var trackModeDesc = (targetTrackMode === 'auto_linked') ? 'Video liên kết & Audio' :
                                    (targetTrackMode === 'source_audio_and_specific_video') ? ('Audio & Video V' + (specificVIdx + 1)) :
                                    (targetTrackMode === 'source_audio_only') ? 'chỉ Audio nguồn' :
                                    (targetTrackMode === 'specific_video_only') ? ('chỉ Video V' + (specificVIdx + 1)) : 'tất cả các Track';

                // NẾU BẬT [KHÉP KHOẢNG TRỐNG (CLOSE GAPS)]
                if (doCloseGaps) {
                    var gapRanges = plan.gapFrames.map(function(g) {
                        return { startSec: frameToSec(g.inF), endSec: frameToSec(g.outF) };
                    });

                    var firstStartSec = frameToSec(chunks[0].inF);
                    var seqStartSec = hasInOutConstraint ? (inPointMs / 1000.0) : 0.0;
                    if (firstStartSec > seqStartSec) {
                        gapRanges.unshift({ startSec: parseFloat(seqStartSec.toFixed(3)), endSec: firstStartSec });
                    }

                    var lastOutSec = frameToSec(chunks[chunks.length - 1].outF);
                    var seqEndSec = hasInOutConstraint ? (outPointMs / 1000.0) :
                                    ((currentTargetInfo && currentTargetInfo.sequenceDurationSec) ? currentTargetInfo.sequenceDurationSec : 0.0);
                    if (seqEndSec > lastOutSec) {
                        gapRanges.push({ startSec: lastOutSec, endSec: parseFloat(seqEndSec.toFixed(3)) });
                    }

                    var removalOptions = {
                        removalAction: 'ripple_delete',
                        trackMode: targetTrackMode,
                        audioSource: activeAudioSource,
                        specificVideoTrackIndex: specificVIdx,
                        sourceClips: activeClips,
                        preliminaryCuts: cleanCuts
                    };

                    setStatus('Đang cắt ranh giới & Khép ' + gapRanges.length + ' khoảng trống trên ' + trackModeDesc + '...');
                    bridge.removeGapsOutsideCaptions(gapRanges, removalOptions, function(res) {
                        if (res && res.success) {
                            setStatus('Thành công! Đã cắt & dồn khít (' + res.removedCount + ' khoảng trống) — đang đồng bộ lại kịch bản...');
                            setTimeout(function() {
                                syncBlocksWithLiveTimeline('autocut', gapRanges);
                            }, 180);
                        } else {
                            setStatus('Lỗi khép khoảng trống: ' + ((res && res.error) ? res.error : ''));
                        }
                    });
                    return;
                }

                // CHẾ ĐỘ THƯỜNG: CHỈ BỔ NHÁT CẮT RAZOR
                if (cleanCuts.length === 0) {
                    setStatus('Không có điểm cắt nào được tạo từ các lựa chọn hiện tại.');
                    return;
                }

                var cutOptions = {
                    trackMode: targetTrackMode,
                    audioSource: activeAudioSource,
                    specificVideoTrackIndex: specificVIdx,
                    sourceClips: activeClips
                };

                setStatus('Đang thực hiện ' + cleanCuts.length + ' nhát cắt trên ' + trackModeDesc + '...');
                bridge.batchRazorTimeline(cleanCuts, cutOptions, function(res) {
                    if (res && res.success) {
                        setStatus('Thành công! Đã bổ ' + res.cutCount + ' nhát cắt trên ' + trackModeDesc + ' khớp 100% phụ đề.');
                        setTimeout(function() {
                            syncBlocksWithLiveTimeline('razor', null);
                        }, 180);
                    } else {
                        setStatus('Lỗi cắt Timeline: ' + ((res && res.error) ? res.error : ''));
                    }
                });
            });
        });
    }
    // 6. ZOOM HÀNG LOẠT CLIP TRÊN MỘT TRACK (không cần kịch bản, chỉ đặt Scale của Motion)
    var trackZoomModal = document.getElementById('track-zoom-modal');
    var selectZoomTrack = document.getElementById('select-zoom-track');
    var selectZoomScope = document.getElementById('select-zoom-scope');
    var selectZoomFreq = document.getElementById('select-zoom-freq');
    var selectZoomDur = document.getElementById('select-zoom-dur');
    var zoomNumberIds = ['min', 'max', 'interval-exact', 'interval-min', 'interval-max', 'dur-exact', 'dur-min', 'dur-max'];

    function zoomNumber(id) {
        var el = document.getElementById('input-zoom-' + id);
        return Math.max(parseInt(el.min, 10) || 1, parseInt(el.value, 10) || parseInt(el.min, 10) || 1);
    }

    function refreshZoomGroups() {
        var freq = selectZoomFreq.value;
        var durRandom = selectZoomDur.value === 'random';
        document.getElementById('group-zoom-interval-exact').style.display = freq === 'fixed' ? 'block' : 'none';
        document.getElementById('group-zoom-interval-rand').style.display = freq === 'random' ? 'flex' : 'none';
        document.getElementById('group-zoom-dur-mode').style.display = freq === 'always' ? 'none' : 'block';
        document.getElementById('group-zoom-dur-exact').style.display = (freq !== 'always' && !durRandom) ? 'block' : 'none';
        document.getElementById('group-zoom-dur-rand').style.display = (freq !== 'always' && durRandom) ? 'flex' : 'none';
    }

    function collectZoomOptions() {
        // Ô "lớn nhất" nhỏ hơn ô "nhỏ nhất" thì kéo bằng nhau, giống cách tab Dựng phim xử lý
        var o = {
            trackIndex: parseInt(selectZoomTrack.value, 10) || 0,
            onlySelected: selectZoomScope.value === 'selected',
            freq: selectZoomFreq.value,
            durMode: selectZoomDur.value,
            min: zoomNumber('min'),
            max: zoomNumber('max'),
            intervalExact: zoomNumber('interval-exact'),
            intervalMin: zoomNumber('interval-min'),
            intervalMax: zoomNumber('interval-max'),
            durExact: zoomNumber('dur-exact'),
            durMin: zoomNumber('dur-min'),
            durMax: zoomNumber('dur-max')
        };
        o.intervalMax = Math.max(o.intervalMax, o.intervalMin);
        o.durMax = Math.max(o.durMax, o.durMin);
        return o;
    }

    function saveZoomSettings() {
        var saved = { scope: selectZoomScope.value, freq: selectZoomFreq.value, dur: selectZoomDur.value };
        zoomNumberIds.forEach(function(id) { saved[id] = document.getElementById('input-zoom-' + id).value; });
        try { localStorage.setItem('cfg_track_zoom', JSON.stringify(saved)); } catch (e) {}
    }

    function loadZoomSettings() {
        var saved = null;
        try { saved = JSON.parse(localStorage.getItem('cfg_track_zoom') || 'null'); } catch (e) {}
        if (!saved) return;
        if (saved.scope) selectZoomScope.value = saved.scope;
        if (saved.freq) selectZoomFreq.value = saved.freq;
        if (saved.dur) selectZoomDur.value = saved.dur;
        zoomNumberIds.forEach(function(id) {
            if (saved[id]) document.getElementById('input-zoom-' + id).value = saved[id];
        });
    }

    function runTrackZoom(zoomOptions, doneLabel) {
        if (trackZoomModal) trackZoomModal.style.display = 'none';
        setStatus('Đang zoom clip trên Track V' + (zoomOptions.trackIndex + 1) + '...');
        bridge.applyTrackZoom(zoomOptions, function(res) {
            if (!res || !res.success) {
                setStatus((res && res.error) ? res.error : 'Zoom thất bại.');
                return;
            }
            var msg = doneLabel + ' ' + res.applied + ' clip.';
            if (res.keyframed > 0) msg += ' Bỏ qua ' + res.keyframed + ' clip đã có keyframe Scale.';
            if (res.noMotion > 0) msg += ' Bỏ qua ' + res.noMotion + ' clip không có Motion.';
            setStatus(msg);
        });
    }

    if (trackZoomModal) {
        loadZoomSettings();
        refreshZoomGroups();
        selectZoomFreq.addEventListener('change', refreshZoomGroups);
        selectZoomDur.addEventListener('change', refreshZoomGroups);

        document.getElementById('btn-track-zoom').addEventListener('click', function() {
            bridge.scanVideoTracks(function(vTracks) {
                if (vTracks && vTracks.length > 0) {
                    var prev = selectZoomTrack.value;
                    selectZoomTrack.innerHTML = '';
                    vTracks.forEach(function(vt, idx) {
                        var opt = document.createElement('option');
                        opt.value = idx;
                        opt.textContent = vt.label;
                        selectZoomTrack.appendChild(opt);
                    });
                    if (prev && prev < vTracks.length) selectZoomTrack.value = prev;
                }
                trackZoomModal.style.display = 'flex';
            });
        });
        document.getElementById('btn-close-zoom-modal-x').addEventListener('click', function() { trackZoomModal.style.display = 'none'; });
        document.getElementById('btn-cancel-zoom-modal').addEventListener('click', function() { trackZoomModal.style.display = 'none'; });

        document.getElementById('btn-confirm-track-zoom').addEventListener('click', function() {
            saveZoomSettings();
            runTrackZoom(collectZoomOptions(), 'Đã zoom');
        });

        // Đặt lại = cùng luật với mức 100% cho mọi clip, khỏi cần hàm riêng bên host.jsx
        document.getElementById('btn-reset-track-zoom').addEventListener('click', function() {
            var o = collectZoomOptions();
            o.freq = 'always';
            o.min = 100;
            o.max = 100;
            runTrackZoom(o, 'Đã đặt lại 100% cho');
        });
    }
    // 4. TÌM KIẾM & THAY THẾ
    if (btnSearchToggle) {
        btnSearchToggle.addEventListener('click', function() {
            searchBar.classList.toggle('active');
            if (searchBar.classList.contains('active')) inputFind.focus();
        });
    }
    if (btnCloseSearch) btnCloseSearch.addEventListener('click', function() { searchBar.classList.remove('active'); });

    if (btnDoFind) {
        btnDoFind.addEventListener('click', function() {
            var query = inputFind.value.trim().toLowerCase();
            if (!query) return;
            var foundIdx = -1;
            for (var i = 0; i < blocks.length; i++) {
                if (blocks[i].text.toLowerCase().indexOf(query) !== -1) { foundIdx = i; break; }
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
    }

    if (btnDoReplaceAll) {
        btnDoReplaceAll.addEventListener('click', function() {
            var f = inputFind.value, r = inputReplace.value;
            if (!f) return;
            historyMgr.pushSnapshot(blocks);
            var c = 0;
            blocks.forEach(function(b) {
                if (b.text.indexOf(f) !== -1) {
                    b.text = b.text.split(f).join(r);
                    if (b.trackIndex !== undefined && b.clipIndex !== undefined) {
                        bridge.updateClipTextDirectly(b.trackIndex, b.clipIndex, b.text);
                    }
                    c++;
                }
            });
            renderUI();
            setStatus('Đã thay thế ' + c + ' vị trí.', true);
        });
    }

    // Nút Hoàn tác & Điều khiển
    if (btnUndo) btnUndo.addEventListener('click', function() {
        var res = historyMgr.undo(blocks);
        if (res) { blocks = res; renderUI(); setStatus('Đã hoàn tác.'); }
    });
    if (btnRedo) btnRedo.addEventListener('click', function() {
        var res = historyMgr.redo(blocks);
        if (res) { blocks = res; renderUI(); setStatus('Đã làm lại.'); }
    });
    if (btnQuickUndo) btnQuickUndo.addEventListener('click', function() { if (btnUndo) btnUndo.click(); });

    if (btnClearScript) btnClearScript.addEventListener('click', function() {
        if (blocks.length === 0) return;
        historyMgr.pushSnapshot(blocks);
        blocks = [];
        currentSrtPath = null;
        currentSrtName = '';
        masterAnchoredBlocks = [];
        lastClipTopologyFp = '';
        isMogrtBound = false;
        lastKnownMogrtFingerprint = '';
        lastRealtimeMogrtFp = '';
        lastRealtimeCapFp = '';
        lastRealtimeAudioFp = '';
        updateSrtSourceBadge();
        renderUI();
        if (currentTargetInfo && currentTargetInfo.clips) {
            checkAutoMatchSidecarSrt(currentTargetInfo.clips);
        }
        setStatus('Đã đóng kịch bản.', true);
    });

    // Chế độ văn bản đã được tinh giản, cố định 100% Khối phụ đề tương tác timeline

    // Modal Re-chunk Controls (Knuth-Plass DP DAG Engine)
    var rechunkModal = document.getElementById('rechunk-modal');
    var btnCancelRechunk = document.getElementById('btn-cancel-rechunk');
    var btnConfirmRechunk = document.getElementById('btn-confirm-rechunk');
    var inputRechunkWords = document.getElementById('input-rechunk-words');
    var selectRechunkLines = document.getElementById('select-rechunk-lines');
    var inputRechunkPause = document.getElementById('input-rechunk-pause');
    var chkRechunkPunct = document.getElementById('chk-rechunk-punct');

    if (btnCancelRechunk) {
        btnCancelRechunk.addEventListener('click', function() {
            if (rechunkModal) rechunkModal.style.display = 'none';
        });
    }
    if (btnConfirmRechunk) {
        btnConfirmRechunk.addEventListener('click', function() {
            if (rechunkModal) rechunkModal.style.display = 'none';
            var maxW = parseInt(inputRechunkWords.value, 10) || 12;
            var maxL = selectRechunkLines ? (parseInt(selectRechunkLines.value, 10) || 2) : 2;
            var pauseMs = inputRechunkPause ? (parseInt(inputRechunkPause.value, 10) || 500) : 500;
            var usePunct = chkRechunkPunct ? chkRechunkPunct.checked : true;
            wrapAction(function() {
                blocks = window.TextTransformer.rechunkWords(blocks, maxW, usePunct, maxL, pauseMs);
            }, 'Đã tái cấu trúc kịch bản Knuth-Plass DAG (' + maxW + ' từ, ' + maxL + ' dòng).');
        });
    }

    // Format Dropdown Actions
    if (btnFormatMenu) {
        btnFormatMenu.addEventListener('click', function(e) {
            e.stopPropagation();
            formatDropdown.classList.toggle('show');
            if (formatDropdown.classList.contains('show')) {
                var r = btnFormatMenu.getBoundingClientRect();
                formatDropdown.style.top = (r.bottom + 2) + 'px';
                formatDropdown.style.left = Math.min(r.left, window.innerWidth - 210) + 'px';
            }
        });
    }
    document.addEventListener('click', function() {
        if (formatDropdown) formatDropdown.classList.remove('show');
        if (srtDropdown) srtDropdown.classList.remove('show');
    });

    // =========================================================================
    // NẠP TRỰC TIẾP FILE .SRT (EXPLORER DRAG-DROP, PROJECT PANEL, DROPDOWN)
    // =========================================================================
    function updateSrtSourceBadge() {
        if (srtSourceBadge) {
            if (currentSrtName) {
                srtSourceBadge.textContent = currentSrtName;
                srtSourceBadge.title = currentSrtPath || currentSrtName;
                srtSourceBadge.style.display = 'inline-block';
            } else {
                srtSourceBadge.textContent = '';
                srtSourceBadge.title = '';
                srtSourceBadge.style.display = 'none';
            }
        }
        if (actSrtSaveSource) {
            if (currentSrtPath && blocks.length > 0) {
                actSrtSaveSource.classList.remove('disabled');
            } else {
                actSrtSaveSource.classList.add('disabled');
            }
        }
    }

    function isSrtFileName(name) {
        return typeof name === 'string' && /\.srt$/i.test(name.trim());
    }

    function refreshBlockAnchors() {
        if (!window.TimelineSync || !blocks || blocks.length === 0 || !currentTargetInfo || !currentTargetInfo.clips || currentTargetInfo.clips.length === 0) {
            return;
        }
        blocks = window.TimelineSync.anchorBlocksToClips(blocks, currentTargetInfo.clips);
        masterAnchoredBlocks = JSON.parse(JSON.stringify(blocks));
        lastClipTopologyFp = window.TimelineSync.clipTopologyFingerprint(currentTargetInfo.clips);
    }

    function syncMasterAnchorsFromBlocks() {
        if (!window.TimelineSync) return;
        if (currentTargetInfo && currentTargetInfo.clips && currentTargetInfo.clips.length > 0) {
            refreshBlockAnchors();
        } else if (blocks && blocks.length > 0) {
            masterAnchoredBlocks = JSON.parse(JSON.stringify(blocks));
        }
    }

    function hideSuggestBanner() {
        suggestedSrt = null;
        if (srtSuggestBanner) srtSuggestBanner.classList.remove('active');
    }

    function showSuggestBanner(name, path) {
        if (!srtSuggestBanner || !srtSuggestText) return;
        var key = (path || name || '').toLowerCase();
        if (!key || key === dismissedSuggestKey) return;
        suggestedSrt = { name: name, path: path };
        srtSuggestText.textContent = 'Tìm thấy SRT đi kèm: ' + name;
        srtSuggestText.title = path || name;
        srtSuggestBanner.classList.add('active');
    }

    function checkAutoMatchSidecarSrt(clips) {
        if (blocks.length > 0 || !clips || clips.length === 0) return;
        var firstMedia = '';
        for (var ci = 0; ci < clips.length; ci++) {
            if (clips[ci] && clips[ci].mediaPath) {
                firstMedia = clips[ci].mediaPath;
                break;
            }
        }
        if (!firstMedia) return;

        var norm = firstMedia.split('\\').join('/');
        var base = norm.split('/').pop() || '';
        var dotIdx = base.lastIndexOf('.');
        var stem = (dotIdx > 0) ? base.slice(0, dotIdx) : base;
        if (!stem) return;

        if (typeof require !== 'undefined') {
            try {
                var fs = require('fs');
                var path = require('path');
                var candidate = path.join(path.dirname(firstMedia), stem + '.srt');
                if (fs.existsSync(candidate)) {
                    showSuggestBanner(path.basename(candidate), candidate);
                    return;
                }
            } catch (eFs) {}
        }

        bridge.scanProjectSrtFiles(function(res) {
            if (blocks.length > 0 || !res || !res.success || !res.items) return;
            var targetStemLower = stem.toLowerCase();
            for (var i = 0; i < res.items.length; i++) {
                var itm = res.items[i];
                var iName = (itm.name || '').toLowerCase();
                var iDot = iName.lastIndexOf('.');
                var iStem = (iDot > 0) ? iName.slice(0, iDot) : iName;
                if (iStem === targetStemLower && itm.path) {
                    showSuggestBanner(itm.name, itm.path);
                    return;
                }
            }
        });
    }

    function getRecentSrtFiles() {
        try {
            var raw = localStorage.getItem('recent_srt_files');
            var list = raw ? JSON.parse(raw) : [];
            return Array.isArray(list) ? list : [];
        } catch (e) {
            return [];
        }
    }

    function rememberRecentSrt(name, filePath) {
        if (!filePath) return;
        var list = getRecentSrtFiles().filter(function(item) {
            return item && item.path && item.path.toLowerCase() !== filePath.toLowerCase();
        });
        list.unshift({ name: name || filePath.split(/[\\/]/).pop(), path: filePath });
        if (list.length > 5) list = list.slice(0, 5);
        try {
            localStorage.setItem('recent_srt_files', JSON.stringify(list));
        } catch (e) {}
    }

    function renderRecentSrtList() {
        if (!srtRecentList) return;
        srtRecentList.innerHTML = '';
        var list = getRecentSrtFiles();
        if (list.length === 0) {
            var emptyEl = document.createElement('div');
            emptyEl.className = 'dropdown-srt-empty';
            emptyEl.textContent = 'Chưa có file gần đây';
            srtRecentList.appendChild(emptyEl);
            return;
        }
        list.forEach(function(item) {
            var row = document.createElement('div');
            row.className = 'dropdown-item';
            row.textContent = item.name;
            row.title = item.path;
            row.addEventListener('click', function(e) {
                e.stopPropagation();
                if (srtDropdown) srtDropdown.classList.remove('show');
                loadSrtFromPath(item.path, item.name);
            });
            srtRecentList.appendChild(row);
        });
    }

    function syncBlocksWithLiveTimeline(reason, fallbackGapRanges) {
        if (!window.TimelineSync) return;
        var srcId = (selectAudioSource && selectAudioSource.value) ? selectAudioSource.value : 'track_0';
        bridge.getClipInfo(srcId, function(res) {
            if (!res || !res.success || !res.clips) return;
            var newFp = window.TimelineSync.clipTopologyFingerprint(res.clips);
            var changed = (newFp !== lastClipTopologyFp);
            currentTargetInfo = res;
            if (changed || !hasWaveformPeaks) {
                fetchTimelineWaveform(res);
            }
            if (!blocks || blocks.length === 0) {
                lastClipTopologyFp = newFp;
                return;
            }
            if (masterAnchoredBlocks.length > 0 && (changed || reason === 'manual' || reason === 'autocut' || reason === 'razor')) {
                var proj = window.TimelineSync.projectBlocksOntoClips(masterAnchoredBlocks, res.clips);
                if (proj.blocks && proj.blocks.length > 0) {
                    historyMgr.pushSnapshot(blocks);
                    blocks = window.SrtParser.sanitizeBlocks(proj.blocks);
                    lastClipTopologyFp = newFp;
                    renderUI();
                    var removedNote = proj.removedCount > 0 ? (' (ẩn ' + proj.removedCount + ' khối thuộc đoạn đã cắt)') : '';
                    setStatus('Đã đồng bộ ' + blocks.length + ' khối & sóng âm theo Timeline mới' + removedNote + '.', true);
                    return;
                }
            }
            if (fallbackGapRanges && fallbackGapRanges.length > 0) {
                historyMgr.pushSnapshot(blocks);
                blocks = window.SrtParser.sanitizeBlocks(window.TimelineSync.remapBlocksAfterRippleGaps(blocks, fallbackGapRanges));
                refreshBlockAnchors();
                renderUI();
                setStatus('Đã cập nhật ' + blocks.length + ' khối phụ đề theo khoảng cắt mới.', true);
                return;
            }
            lastClipTopologyFp = newFp;
        });
    }

    function checkClipTopologyOnFocus() {
        if (!window.TimelineSync || isProcessing || isUserInteracting || isTypingActive() || !csInterface) return;
        if (!blocks || blocks.length === 0 || masterAnchoredBlocks.length === 0) return;
        var srcId = (selectAudioSource && selectAudioSource.value) ? selectAudioSource.value : 'track_0';
        bridge.getClipInfo(srcId, function(res) {
            if (!res || !res.success || !res.clips) return;
            var newFp = window.TimelineSync.clipTopologyFingerprint(res.clips);
            if (lastClipTopologyFp && newFp !== lastClipTopologyFp) {
                currentTargetInfo = res;
                fetchTimelineWaveform(res);
                var proj = window.TimelineSync.projectBlocksOntoClips(masterAnchoredBlocks, res.clips);
                if (proj.blocks && proj.blocks.length > 0) {
                    historyMgr.pushSnapshot(blocks);
                    blocks = window.SrtParser.sanitizeBlocks(proj.blocks);
                    lastClipTopologyFp = newFp;
                    renderUI();
                    setStatus('Tự động đồng bộ ' + blocks.length + ' khối phụ đề theo thay đổi trên Timeline Premiere.', true);
                } else {
                    lastClipTopologyFp = newFp;
                }
            } else if (!lastClipTopologyFp) {
                lastClipTopologyFp = newFp;
            }
        });
    }

    function loadSrtFromText(srtText, sourceName, filePath) {
        var parsed = window.SrtParser.parseSrtText(srtText || '');
        if (!parsed || parsed.length === 0) {
            setStatus('File .SRT rỗng hoặc không đúng định dạng: ' + (sourceName || ''));
            return false;
        }
        historyMgr.pushSnapshot(blocks);
        blocks = window.SrtParser.sanitizeBlocks(parsed);
        originalBlocks = JSON.parse(JSON.stringify(blocks));
        currentSrtPath = filePath || null;
        currentSrtName = sourceName || (filePath ? filePath.split(/[\\/]/).pop() : 'Imported.srt');
        if (currentSrtPath) rememberRecentSrt(currentSrtName, currentSrtPath);
        hideSuggestBanner();
        updateSrtSourceBadge();
        refreshBlockAnchors();
        renderUI();
        if (!currentTargetInfo && typeof loadTargetClipInfo === 'function') {
            loadTargetClipInfo();
        } else if (!hasWaveformPeaks && currentTargetInfo) {
            fetchTimelineWaveform(currentTargetInfo);
        }
        setStatus('Đã nạp ' + blocks.length + ' khối từ ' + currentSrtName + ' — sẵn sàng Edit / Cut Timeline!', true);
        return true;
    }

    function loadSrtFromPath(filePath, displayName) {
        if (!filePath || !isSrtFileName(filePath)) {
            setStatus('Chỉ hỗ trợ file định dạng .SRT.');
            return;
        }
        var baseName = displayName || filePath.split(/[\\/]/).pop();
        bridge.readTextFile(filePath, function(res) {
            if (!res || !res.success) {
                setStatus('Không đọc được file .SRT: ' + ((res && res.error) ? res.error : baseName));
                return;
            }
            loadSrtFromText(res.content, baseName, filePath);
        });
    }

    function loadSelectedProjectSrt(fromDrop) {
        bridge.getSelectedProjectSrt(function(res) {
            if (res && res.success && res.path) {
                loadSrtFromPath(res.path, res.name);
            } else if (fromDrop) {
                setStatus('Hãy chọn hoặc kéo đúng file .SRT từ Project Panel (hoặc File Explorer).');
            } else {
                setStatus((res && res.error) ? res.error : 'Không thấy file .SRT đang chọn trong Project Panel.');
            }
        });
    }

    function populateProjectSrtDropdown() {
        if (!srtProjectList) return;
        srtProjectList.innerHTML = '<div class="dropdown-srt-empty">Đang quét file .SRT trong Project...</div>';
        bridge.scanProjectSrtFiles(function(res) {
            srtProjectList.innerHTML = '';
            var items = (res && res.success && res.items) ? res.items : [];
            if (items.length === 0) {
                var emptyEl = document.createElement('div');
                emptyEl.className = 'dropdown-srt-empty';
                emptyEl.textContent = (res && res.error) ? res.error : 'Không tìm thấy file .SRT trong Project';
                srtProjectList.appendChild(emptyEl);
                return;
            }
            items.forEach(function(item) {
                var row = document.createElement('div');
                row.className = 'dropdown-item';
                row.textContent = item.binPath ? (item.binPath + ' / ' + item.name) : item.name;
                row.title = item.path;
                row.addEventListener('click', function(e) {
                    e.stopPropagation();
                    if (srtDropdown) srtDropdown.classList.remove('show');
                    loadSrtFromPath(item.path, item.name);
                });
                srtProjectList.appendChild(row);
            });
        });
    }

    if (btnSrtMenu && srtDropdown) {
        btnSrtMenu.addEventListener('click', function(e) {
            e.stopPropagation();
            if (formatDropdown) formatDropdown.classList.remove('show');
            if (applyDropdown) applyDropdown.classList.remove('show');
            var willShow = !srtDropdown.classList.contains('show');
            srtDropdown.classList.toggle('show');
            if (willShow) {
                var r = btnSrtMenu.getBoundingClientRect();
                srtDropdown.style.top = (r.bottom + 2) + 'px';
                srtDropdown.style.left = Math.max(4, Math.min(r.left, window.innerWidth - 238)) + 'px';
                updateSrtSourceBadge();
                populateProjectSrtDropdown();
                renderRecentSrtList();
            }
        });
    }

    if (btnSrtSuggestLoad) {
        btnSrtSuggestLoad.addEventListener('click', function() {
            if (!suggestedSrt || !suggestedSrt.path) return;
            var target = suggestedSrt;
            hideSuggestBanner();
            loadSrtFromPath(target.path, target.name);
        });
    }
    if (btnSrtSuggestClose) {
        btnSrtSuggestClose.addEventListener('click', function() {
            if (suggestedSrt) {
                dismissedSuggestKey = (suggestedSrt.path || suggestedSrt.name || '').toLowerCase();
            }
            hideSuggestBanner();
        });
    }
    if (actSrtSyncTopology) {
        actSrtSyncTopology.addEventListener('click', function() {
            if (srtDropdown) srtDropdown.classList.remove('show');
            syncBlocksWithLiveTimeline('manual', null);
        });
    }

    function triggerOpenLocalSrt() {
        if (srtDropdown) srtDropdown.classList.remove('show');
        if (inputSrtFile) {
            inputSrtFile.value = '';
            inputSrtFile.click();
        }
    }

    if (actSrtOpenFile) actSrtOpenFile.addEventListener('click', triggerOpenLocalSrt);
    if (btnEmptyOpenSrt) btnEmptyOpenSrt.addEventListener('click', triggerOpenLocalSrt);

    if (inputSrtFile) {
        inputSrtFile.addEventListener('change', function() {
            var file = (this.files && this.files.length > 0) ? this.files[0] : null;
            if (!file) return;
            if (!isSrtFileName(file.name)) {
                setStatus('Vui lòng chọn file có đuôi .srt');
                return;
            }
            if (file.path) {
                loadSrtFromPath(file.path, file.name);
            } else {
                var reader = new FileReader();
                reader.onload = function() {
                    loadSrtFromText(reader.result, file.name, null);
                };
                reader.onerror = function() {
                    setStatus('Không đọc được file: ' + file.name);
                };
                reader.readAsText(file, 'utf-8');
            }
        });
    }

    if (actSrtFromSelection) {
        actSrtFromSelection.addEventListener('click', function() {
            if (srtDropdown) srtDropdown.classList.remove('show');
            loadSelectedProjectSrt(false);
        });
    }
    if (btnEmptyProjectSrt) {
        btnEmptyProjectSrt.addEventListener('click', function() {
            loadSelectedProjectSrt(false);
        });
    }

    if (actSrtSaveSource) {
        actSrtSaveSource.addEventListener('click', function() {
            if (srtDropdown) srtDropdown.classList.remove('show');
            if (!currentSrtPath || blocks.length === 0) return;
            var srtPayload = window.SrtParser.buildSrtText(blocks);
            bridge.writeTextFile(currentSrtPath, srtPayload, function(res) {
                if (res && res.success) {
                    setStatus('Đã lưu đè ' + blocks.length + ' khối vào ' + currentSrtName);
                } else {
                    setStatus('Lỗi lưu file .SRT: ' + ((res && res.error) ? res.error : ''));
                }
            });
        });
    }

    // Kéo thả toàn cục: Hỗ trợ cả File Explorer lẫn Project Panel (Media Pool) của Premiere
    var dragDepth = 0;
    function setDropOverlayVisible(visible) {
        if (!srtDropOverlay) return;
        if (visible) srtDropOverlay.classList.add('active');
        else srtDropOverlay.classList.remove('active');
    }

    window.addEventListener('dragenter', function(e) {
        e.preventDefault();
        dragDepth++;
        setDropOverlayVisible(true);
    });
    window.addEventListener('dragover', function(e) {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
    });
    window.addEventListener('dragleave', function(e) {
        e.preventDefault();
        dragDepth = Math.max(0, dragDepth - 1);
        if (dragDepth === 0) setDropOverlayVisible(false);
    });
    window.addEventListener('drop', function(e) {
        e.preventDefault();
        e.stopPropagation();
        dragDepth = 0;
        setDropOverlayVisible(false);

        var dt = e.dataTransfer;
        if (dt && dt.files && dt.files.length > 0) {
            var srtFile = null;
            for (var fi = 0; fi < dt.files.length; fi++) {
                if (isSrtFileName(dt.files[fi].name)) {
                    srtFile = dt.files[fi];
                    break;
                }
            }
            if (!srtFile) {
                setStatus('Chỉ hỗ trợ kéo thả file định dạng .SRT.');
                return;
            }
            if (srtFile.path) {
                loadSrtFromPath(srtFile.path, srtFile.name);
            } else {
                var reader = new FileReader();
                reader.onload = function() {
                    loadSrtFromText(reader.result, srtFile.name, null);
                };
                reader.readAsText(srtFile, 'utf-8');
            }
            return;
        }

        // Trường hợp kéo URI hoặc kéo ProjectItem từ Media Pool (dataTransfer.files rỗng)
        var rawUri = dt ? (dt.getData('text/uri-list') || dt.getData('text/plain') || '') : '';
        if (rawUri) {
            var firstLine = rawUri.split(/[\r\n]+/)[0].trim();
            if (/^file:\/\/\//i.test(firstLine) && isSrtFileName(firstLine)) {
                var decodedPath = decodeURIComponent(firstLine.replace(/^file:\/\/\//i, ''));
                if (/^[a-zA-Z]:\//.test(decodedPath) || /^\//.test(decodedPath)) {
                    loadSrtFromPath(decodedPath, decodedPath.split(/[\\/]/).pop());
                    return;
                }
            }
        }

        // Fallback chuẩn CEP: Lấy file .SRT đang được chọn/kéo trong Project Panel
        loadSelectedProjectSrt(true);
    });

    function wrapAction(fn, msg) {
        if (blocks.length === 0) return;
        historyMgr.pushSnapshot(blocks);
        fn();
        blocks = window.SrtParser.sanitizeBlocks(blocks);
        syncMasterAnchorsFromBlocks();
        renderUI();
        setStatus(msg, true);
    }

    var actQuick10 = document.getElementById('act-rechunk-quick-10');
    if (actQuick10) {
        actQuick10.addEventListener('click', function() {
            wrapAction(function() {
                blocks = window.TextTransformer.rechunkWords(blocks, 10, true, 1, defaultRechunkPause);
            }, 'Đã tái cấu trúc: 10 từ/khối (Shorts/TikTok).');
        });
    }
    var actQuick12 = document.getElementById('act-rechunk-quick-12');
    if (actQuick12) {
        actQuick12.addEventListener('click', function() {
            wrapAction(function() {
                blocks = window.TextTransformer.rechunkWords(blocks, 12, true, 2, defaultRechunkPause);
            }, 'Đã tái cấu trúc: 12 từ/khối (Chuẩn TV).');
        });
    }
    var actQuick15 = document.getElementById('act-rechunk-quick-15');
    if (actQuick15) {
        actQuick15.addEventListener('click', function() {
            wrapAction(function() {
                blocks = window.TextTransformer.rechunkWords(blocks, 15, true, 2, defaultRechunkPause);
            }, 'Đã tái cấu trúc: 15 từ/khối (Ngang dài).');
        });
    }
    document.getElementById('act-snap-captions').addEventListener('click', function() {
        wrapAction(function() { window.TextTransformer.snapCaptions(blocks, 800); }, 'Đã snap khít khoảng hở.');
    });
    document.getElementById('act-clean-fillers').addEventListener('click', function() {
        if (blocks.length === 0) return;
        historyMgr.pushSnapshot(blocks);
        var res = window.TextTransformer.cleanFillers(blocks);
        blocks = res.blocks;
        renderUI();
        setStatus('Đã xóa ' + res.cleanedCount + ' từ đệm rác (' + res.deletedBlocks + ' khối rỗng đã lọc).', true);
    });
    document.getElementById('act-rechunk').addEventListener('click', function() {
        if (blocks.length === 0) return;
        if (formatDropdown) formatDropdown.classList.remove('show');
        var rModal = document.getElementById('rechunk-modal');
        if (rModal) rModal.style.display = 'flex';
    });
    document.getElementById('act-case-sentence').addEventListener('click', function() {
        wrapAction(function() { window.TextTransformer.applyCase(blocks, 'sentence'); }, 'Đã chuyển thành Sentence case.');
    });
    document.getElementById('act-case-title').addEventListener('click', function() {
        wrapAction(function() { window.TextTransformer.applyCase(blocks, 'title'); }, 'Đã chuyển thành Title Case.');
    });
    document.getElementById('act-case-upper').addEventListener('click', function() {
        wrapAction(function() { window.TextTransformer.applyCase(blocks, 'upper'); }, 'Đã viết hoa toàn bộ.');
    });
    document.getElementById('act-case-lower').addEventListener('click', function() {
        wrapAction(function() { window.TextTransformer.applyCase(blocks, 'lower'); }, 'Đã viết thường toàn bộ.');
    });

    // 1-Click AI Transcribe: MẶC ĐỊNH TỰ ĐỘNG GẮN VÀO TIMELINE NGAY SAU KHI TẠO
    if (btnAiTranscribe) {
        btnAiTranscribe.addEventListener('click', function() {
            if (isProcessing || !isBackendOnline || !csInterface) return;
            var srcId = selectAudioSource.value || 'track_0';
            btnAiTranscribe.disabled = true;
            btnAiTranscribe.style.opacity = '0.6';
            isProcessing = true;
            setStatus('Đang quét các phân đoạn cắt xén trên Timeline...');

            bridge.getClipInfo(srcId, function(clipRes) {
                if (!clipRes || !clipRes.success || !clipRes.clips || clipRes.clips.length === 0) {
                    isProcessing = false;
                    btnAiTranscribe.disabled = false;
                    btnAiTranscribe.style.opacity = '1.0';
                    setStatus('Không tìm thấy clip âm thanh: ' + ((clipRes && clipRes.error) ? clipRes.error : 'Track rỗng'));
                    return;
                }
                currentTargetInfo = clipRes;
                setStatus('Đang kết xuất âm thanh Sequence ngầm (' + clipRes.clips.length + ' clips)...');

                fetch(API_BASE_URL + '/api/transcribe', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ clips: clipRes.clips, language: 'auto' })
                })
                .then(function(r) {
                    setStatus('AI đang nhận diện câu thoại khớp từng mili-giây...');
                    return r.json();
                })
                .then(function(d) {
                    isProcessing = false;
                    btnAiTranscribe.disabled = false;
                    btnAiTranscribe.style.opacity = '1.0';
                    if (!d.success) throw new Error(d.error);

                    if (d.peaks && d.duration_ms) {
                        hasWaveformPeaks = true;
                        visualTimeline.trackDurationMs = d.duration_ms;
                        visualTimeline.durationMs = d.duration_ms;
                        visualTimeline.setWaveformData(d.peaks);
                    }

                    historyMgr.pushSnapshot(blocks);
                    blocks = window.SrtParser.parseSrtText(d.srt_content);
                    originalBlocks = JSON.parse(JSON.stringify(blocks));
                    currentSrtPath = null;
                    currentSrtName = '';
                    hideSuggestBanner();
                    updateSrtSourceBadge();
                    refreshBlockAnchors();
                    renderUI();

                    // TỰ ĐỘNG GẮN VÀO TIMELINE THEO CHẾ ĐỘ MẶC ĐỊNH ĐÃ CẤU HÌNH
                    if (autoImportMode !== 'manual') {
                        setStatus('Đang tự động khoá phụ đề vào Timeline (' + (autoImportMode === 'native_caption' ? 'Native Caption' : 'Graphic MOGRT') + ')...');
                        executeApplyCaptionToTimeline(autoImportMode, function(res) {
                            if (res && res.success) {
                                setStatus('Hoàn tất! Phụ đề đã được tự động gắn vào Timeline và khớp 100% video.', true);
                            } else {
                                setStatus('Đã tạo phụ đề (Nhấn nút [+] để gắn thủ công vào Timeline).', true);
                            }
                        });
                    } else {
                        setStatus('Hoàn tất! Đã trích xuất ' + blocks.length + ' khối phụ đề (Chế độ thủ công).', true);
                    }
                })
                .catch(function(err) {
                    isProcessing = false;
                    btnAiTranscribe.disabled = false;
                    btnAiTranscribe.style.opacity = '1.0';
                    setStatus('Lỗi AI: ' + err.message);
                });
            });
        });
    }

    // Backend Health Poll (chạy ngay lúc khởi động để vẽ waveform tức thì nếu AI Server đang bật)
    function checkBackendHealth() {
        fetch(API_BASE_URL + '/api/health')
            .then(function(r) { return r.json(); })
            .then(function(d) {
                var wasOnline = isBackendOnline;
                isBackendOnline = (d.status === 'ok');
                backendDot.className = 'status-dot' + (isBackendOnline ? ' online' : '');
                backendText.textContent = isBackendOnline ? 'AI Online' : 'AI Offline';
                if (isBackendOnline && (!wasOnline || !hasWaveformPeaks) && currentTargetInfo && currentTargetInfo.clips) {
                    fetchTimelineWaveform(currentTargetInfo);
                }
            })
            .catch(function() {
                isBackendOnline = false;
                backendDot.className = 'status-dot';
                backendText.textContent = 'AI Offline';
            });
    }
    checkBackendHealth();
    setInterval(checkBackendHealth, 3500);

    /*
     * [QUAN TRỌNG - CHIỀU A: ĐỒNG BỘ TỰ ĐỘNG TỪ PREMIERE VỀ PLUGIN]:
     * Kiểm tra fingerprint mốc thời gian Native Caption trên Timeline. Nếu phát hiện
     * user đã dời/cắt clip trên Premiere, tự động nạp lại toạ độ lên Audio Waveform.
     */
    function syncMogrtFromTimelineIfChanged(forceImmediate) {
        if (!isMogrtBound || isUserInteracting || isTypingActive() || isSyncingFromTimeline || !csInterface) return;
        bridge.getMogrtTrackFingerprint(activeMogrtTrackIndex, function(currentFp) {
            if (!currentFp) return;
            if (!forceImmediate && currentFp === lastKnownMogrtFingerprint) return;
            if (!forceImmediate && !lastKnownMogrtFingerprint) {
                lastKnownMogrtFingerprint = currentFp;
                return;
            }
            lastKnownMogrtFingerprint = currentFp;
            isSyncingFromTimeline = true;
            bridge.extractMogrtFromVideoTrack(activeMogrtTrackIndex, function(res) {
                isSyncingFromTimeline = false;
                if (res && res.success && res.blocks && res.blocks.length > 0) {
                    res.blocks.forEach(function(b) {
                        b.text = b.encodedText ? decodeURIComponent(b.encodedText) : (b.text || '');
                    });
                    var incoming = window.SrtParser.sanitizeBlocks(res.blocks);
                    var hasDiff = (incoming.length !== blocks.length);
                    if (!hasDiff) {
                        for (var di = 0; di < incoming.length; di++) {
                            if (incoming[di].text !== blocks[di].text ||
                                Math.abs(incoming[di].startMs - blocks[di].startMs) > 5 ||
                                Math.abs(incoming[di].endMs - blocks[di].endMs) > 5) {
                                hasDiff = true;
                                break;
                            }
                            blocks[di].trackIndex = incoming[di].trackIndex;
                            blocks[di].clipIndex = incoming[di].clipIndex;
                            blocks[di].trackType = incoming[di].trackType;
                        }
                    }
                    if (!hasDiff && !forceImmediate) return;
                    historyMgr.pushSnapshot(blocks);
                    blocks = incoming;
                    lastRealtimeMogrtFp = buildRealtimeMogrtFpFromBlocks(activeMogrtTrackIndex, blocks);
                    refreshBlockAnchors();
                    renderUI();
                    setStatus('Đồng bộ realtime MOGRT (V' + (activeMogrtTrackIndex + 1) + '): Đã cập nhật chữ & mốc giờ.', true);
                }
            });
        });
    }

    function syncCaptionsFromTimelineIfChanged() {
        if (isMogrtBound || currentSrtPath || isUserInteracting || isTypingActive() || isSyncingFromTimeline || !csInterface) return;
        bridge.getNativeCaptionFingerprint(function(currentFp) {
            if (!currentFp || currentFp === lastKnownTimelineFingerprint) return;
            // Lần đầu nhận diện fingerprint khởi tạo
            if (!lastKnownTimelineFingerprint) {
                lastKnownTimelineFingerprint = currentFp;
                return;
            }
            // Phát hiện thay đổi mốc thời gian trên Timeline Premiere
            lastKnownTimelineFingerprint = currentFp;
            isSyncingFromTimeline = true;
            bridge.extractCaptions('video_0', function(res) {
                isSyncingFromTimeline = false;
                if (res && res.success && res.blocks && res.blocks.length > 0) {
                    if (res.isEncoded) {
                        res.blocks.forEach(function(b) {
                            b.text = b.encodedText ? decodeURIComponent(b.encodedText) : (b.text || '');
                        });
                    }
                    blocks = res.blocks;
                    renderUI();
                    setStatus('Đồng bộ 2 chiều: Đã cập nhật vị trí phụ đề từ Timeline Premiere.', false);
                }
            });
        });
    }

    // [TỐI ƯU HÓA HIỆU NĂNG]: Chỉ đồng bộ khi người dùng click/chuyển con trỏ chuột quay lại Extension.
    // Tuyệt đối KHÔNG chạy Polling ngầm liên tục để Premiere Pro đạt 60fps mượt mà khi multi-select/di chuyển clips!
    window.addEventListener('focus', function() {
        syncMogrtFromTimelineIfChanged();
        syncCaptionsFromTimelineIfChanged();
        checkClipTopologyOnFocus();
    });

    // Timeline Polling: Đồng bộ Playhead + MOGRT / Media Track Realtime (~125ms)
    bridge.startPolling(function() { return 0; }, function(posMs) {
        visualTimeline.setPosition(posMs, true);
        var found = -1;
        for (var i = 0; i < blocks.length; i++) {
            if (posMs >= blocks[i].startMs && posMs <= blocks[i].endMs) { found = i; break; }
        }
        if (found !== activePlayheadIndex) {
            if (activePlayheadIndex !== -1) {
                var oldCard = blocksView.querySelector('.subtitle-card[data-index="' + activePlayheadIndex + '"]');
                if (oldCard) oldCard.classList.remove('active-playback');
            }
            activePlayheadIndex = found;
            if (activePlayheadIndex !== -1) {
                var newCard = blocksView.querySelector('.subtitle-card[data-index="' + activePlayheadIndex + '"]');
                if (newCard) {
                    newCard.classList.add('active-playback');
                    newCard.scrollIntoView({ block: 'nearest' });
                }
            }
        }
    }, null, 125, function() {
        var srcVal = (selectAudioSource && selectAudioSource.value) ? selectAudioSource.value : 'track_0';
        var aIdx = -1;
        if (blocks.length > 0 && masterAnchoredBlocks.length > 0 && srcVal.indexOf('track_') === 0) {
            aIdx = parseInt(srcVal.split('_')[1], 10);
            if (isNaN(aIdx)) aIdx = 0;
        }
        return {
            mogrtTrackIdx: (blocks.length > 0) ? activeMogrtTrackIndex : -1,
            prevMogrtFp: lastRealtimeMogrtFp,
            prevCapFp: lastRealtimeCapFp,
            audioTrackIdx: aIdx
        };
    }, function(snap) {
        if (isUserInteracting || isProcessing || isSyncingFromTimeline) return;

        function applyRealtimeBoundsToBlocks(bounds, trackIdx, trackType) {
            for (var bi = 0; bi < bounds.length; bi++) {
                blocks[bi].startMs = bounds[bi][0];
                blocks[bi].endMs = bounds[bi][1];
                blocks[bi].clipIndex = bounds[bi][2];
                if (trackIdx !== undefined) blocks[bi].trackIndex = trackIdx;
                if (trackType) blocks[bi].trackType = trackType;
            }
            var lastEnd = blocks[blocks.length - 1].endMs;
            var effDur = Math.max(visualTimeline.trackDurationMs || 0, lastEnd);
            visualTimeline.setDuration(effDur);
            updateBadgesOnly();
        }

        // 1. Đồng bộ realtime MOGRT Video Track (mốc In/Out, di chuyển, cắt/xoá, và chữ)
        if (blocks.length > 0 && snap.mogrtFp) {
            if (!isMogrtBound && snap.mogrtFp.indexOf('v' + activeMogrtTrackIndex + ':' + blocks.length + '|') === 0) {
                isMogrtBound = true;
                for (var mbi = 0; mbi < blocks.length; mbi++) {
                    if (blocks[mbi].trackIndex === undefined) blocks[mbi].trackIndex = activeMogrtTrackIndex;
                    if (blocks[mbi].clipIndex === undefined) blocks[mbi].clipIndex = mbi;
                    if (!blocks[mbi].trackType) blocks[mbi].trackType = 'video';
                }
            }
            if (!lastRealtimeMogrtFp) {
                lastRealtimeMogrtFp = snap.mogrtFp;
            } else if (snap.mogrtFp !== lastRealtimeMogrtFp) {
                lastRealtimeMogrtFp = snap.mogrtFp;
                var bounds = snap.mogrtBounds;
                if (bounds && bounds.length === blocks.length && bounds.length > 0) {
                    isMogrtBound = true;
                    applyRealtimeBoundsToBlocks(bounds, activeMogrtTrackIndex, 'video');
                } else if (isMogrtBound) {
                    syncMogrtFromTimelineIfChanged(true);
                }
            }
            if (isMogrtBound) {
                realtimeTextPollCounter++;
                if (realtimeTextPollCounter >= 4) {
                    realtimeTextPollCounter = 0;
                    syncMogrtFromTimelineIfChanged(false);
                }
            }
        }

        // 2. Đồng bộ realtime Native Caption Track C1 (giữ nguyên chữ trong Extension, nhảy mốc giờ & Waveform tức thì)
        if (blocks.length > 0 && snap.capFp) {
            if (!lastRealtimeCapFp) {
                lastRealtimeCapFp = snap.capFp;
            } else if (snap.capFp !== lastRealtimeCapFp) {
                lastRealtimeCapFp = snap.capFp;
                var cBounds = snap.capBounds;
                if (cBounds && cBounds.length === blocks.length && cBounds.length > 0) {
                    applyRealtimeBoundsToBlocks(cBounds, 0, 'caption');
                }
            }
        }

        // 3. Đồng bộ realtime Media Track A1 (khi làm việc với SRT chưa gắn MOGRT)
        if (!isMogrtBound && snap.audioFp) {
            if (!lastRealtimeAudioFp) {
                lastRealtimeAudioFp = snap.audioFp;
            } else if (snap.audioFp !== lastRealtimeAudioFp) {
                lastRealtimeAudioFp = snap.audioFp;
                clearTimeout(realtimeAudioSyncTimer);
                realtimeAudioSyncTimer = setTimeout(function() {
                    syncBlocksWithLiveTimeline('realtime', null);
                }, 250);
            }
        }
    });

    // Bộ điều hướng phím tắt toàn cục NLE Pro chuẩn DaVinci / Premiere
    function isTypingActive() {
        if (typeof document.hasFocus === 'function' && !document.hasFocus()) return false;
        var el = document.activeElement;
        if (!el) return false;
        var tag = el.tagName.toLowerCase();
        return (tag === 'input' || tag === 'textarea' || el.isContentEditable);
    }

    function getAdjacentBoundary(currentPosMs, direction) {
        var boundaries = [];
        blocks.forEach(function(b) {
            boundaries.push(b.startMs);
            boundaries.push(b.endMs);
        });
        boundaries.sort(function(a, b) { return a - b; });
        if (boundaries.length === 0) return null;

        if (direction === 'prev') {
            var candidatesPrev = boundaries.filter(function(t) { return t < (currentPosMs - 30); });
            return candidatesPrev.length > 0 ? candidatesPrev[candidatesPrev.length - 1] : 0;
        } else {
            var candidatesNext = boundaries.filter(function(t) { return t > (currentPosMs + 30); });
            return candidatesNext.length > 0 ? candidatesNext[0] : null;
        }
    }

    window.addEventListener('keydown', function(e) {
        // Phím tắt Zoom Audio Wave DAW toàn cục
        if ((e.ctrlKey || e.metaKey) && (e.key === '=' || e.key === '+')) {
            e.preventDefault();
            visualTimeline.zoomIn();
            return;
        }
        if ((e.ctrlKey || e.metaKey) && (e.key === '-' || e.key === '_')) {
            e.preventDefault();
            visualTimeline.zoomOut();
            return;
        }
        if ((e.ctrlKey || e.metaKey) && e.key === '0') {
            e.preventDefault();
            visualTimeline.resetZoom();
            return;
        }

        if (isTypingActive()) return;

        if (e.key === 'c' || e.key === 'C') {
            e.preventDefault();
            var curMs = visualTimeline.currentPosMs || 0;
            if (splitBlockAtTime(curMs)) {
                historyMgr.pushSnapshot(blocks);
                renderUI();
                bridge.razorAtSeconds((curMs / 1000.0).toFixed(3));
                setStatus('Đã cắt khối tại Playhead ' + (curMs / 1000.0).toFixed(2) + 's (Phím C).', true);
            }
            return;
        }

        if (e.shiftKey && (e.key === '1' || e.key === '!')) {
            e.preventDefault();
            bridge.jumpToTimeline(0);
            visualTimeline.setPosition(0, false);
            setStatus('Đầu Timeline (Shift+1)');
            return;
        }

        if (e.shiftKey && (e.key === '3' || e.key === '#')) {
            e.preventDefault();
            var endMs = visualTimeline.durationMs || 0;
            bridge.jumpToTimeline(endMs);
            visualTimeline.setPosition(endMs, false);
            setStatus('Cuối Timeline (Shift+3)');
            return;
        }

        if ((e.ctrlKey || e.metaKey) && e.key === '1') {
            e.preventDefault();
            var targetPrev = getAdjacentBoundary(visualTimeline.currentPosMs || 0, 'prev');
            if (targetPrev !== null) {
                bridge.jumpToTimeline(targetPrev);
                visualTimeline.setPosition(targetPrev, false);
                setStatus('Mốc phụ đề trước: ' + (targetPrev / 1000.0).toFixed(2) + 's (Ctrl+1)');
            }
            return;
        }

        if ((e.ctrlKey || e.metaKey) && e.key === '3') {
            e.preventDefault();
            var targetNext = getAdjacentBoundary(visualTimeline.currentPosMs || 0, 'next');
            if (targetNext !== null) {
                bridge.jumpToTimeline(targetNext);
                visualTimeline.setPosition(targetNext, false);
                setStatus('Mốc phụ đề sau: ' + (targetNext / 1000.0).toFixed(2) + 's (Ctrl+3)');
            }
            return;
        }

        if ((e.ctrlKey || e.metaKey) && (e.key === 'b' || e.key === 'B')) {
            e.preventDefault();
            var tIdx = activePlayheadIndex >= 0 ? activePlayheadIndex : 0;
            if (blocks[tIdx]) splitBlock(tIdx);
            return;
        }

        if ((e.ctrlKey || e.metaKey) && (e.key === 'j' || e.key === 'J')) {
            e.preventDefault();
            var mIdx = activePlayheadIndex >= 0 ? activePlayheadIndex : 0;
            if (mIdx < blocks.length - 1) mergeBlockWithNext(mIdx);
            return;
        }
    });

    window.addEventListener('resize', function() {
        visualTimeline.resize();
    });

    // [SEQUENCE MUTATION WATCHDOG LISTENER]: Tự động làm tươi khi người dùng đổi Sequence hoặc FPS
    bridge.onSequenceMutated = function(newSnap) {
        setStatus('Phát hiện thay đổi Sequence / FPS: Đang tự động đồng bộ lại...', false);
        refreshAudioTracksOnly();
    };

    refreshAudioTracksOnly();
    renderUI();
});
