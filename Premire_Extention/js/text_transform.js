/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * TextTransformer Module: Tái cấu trúc phân đoạn và gom khối kịch bản tự nhiên.
 * Chuyển giao nguyên vẹn thuật toán Knuth-Plass DP DAG Chunker & Orphan Healer từ ChunkBuilder Python.
 */
(function(window) {
    'use strict';

    var SENTENCE_END_RE = /[.?!…。？！]+["']?$/;
    var CLAUSE_BREAK_RE = /[,;:—–，；：]+["']?$/;
    var STRIP_NON_WORD_RE = /[^\w\u00C0-\u024F\u1EA0-\u1EF9]/gi;

    var NO_BREAK_AFTER = new Set([
        "the", "a", "an", "so", "very", "too", "really", "quite", "extremely", "pretty",
        "more", "most", "my", "your", "his", "her", "its", "our", "their", "this", "that",
        "these", "those", "of", "to", "in", "for", "on", "with", "at", "by", "from", "up",
        "about", "into", "over", "after", "under", "between", "without",
        "của", "và", "những", "các", "một", "rất", "quá", "cực kỳ", "thật", "đến", "ở",
        "cho", "với", "tại", "từ", "vào", "như", "được", "bị", "do", "bởi", "để", "thì",
        "mà", "nhưng", "tuy", "nếu", "hoặc", "hay", "vì", "nên", "song", "rồi", "khi",
        "lúc", "trong", "trên", "dưới", "giữa", "sau", "trước", "cùng", "về", "theo",
        "đang", "đã", "sẽ", "cũng", "vẫn", "chỉ", "lại", "cứ", "hãy", "đừng", "chớ"
    ]);

    var ABBREVIATIONS = new Set([
        "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "vs", "etc", "eg", "ie",
        "st", "co", "inc", "ltd", "approx", "no", "vol", "fig",
        "tp", "ô", "bà", "ông", "cô", "th", "tx", "tsp", "tbsp", "vn", "usa", "uk"
    ]);

    var VALID_STANDALONE_WORDS = new Set([
        "yes", "no", "wow", "oh", "okay", "ok", "cool", "hi", "hello", "hey", "bye",
        "goodbye", "thanks", "sure", "yep", "nope", "yeah", "bravo", "bingo", "ouch",
        "exactly", "never", "absolutely", "right", "wrong", "wait", "stop", "look",
        "vâng", "dạ", "ừ", "uh", "không", "có", "đúng", "chuẩn", "tuyệt", "chào", "ơi",
        "khoan", "dừng", "kìa", "nhìn", "được", "thôi"
    ]);

    function cleanWord(str) {
        return (str || '').replace(STRIP_NON_WORD_RE, '').toLowerCase();
    }

    function isTrueSentenceEnd(wordObj) {
        if (!wordObj || !wordObj.word) return false;
        var stripped = wordObj.word.trim();
        if (!SENTENCE_END_RE.test(stripped)) return false;
        var core = cleanWord(stripped);
        return !ABBREVIATIONS.has(core);
    }

    function calculateChunkLoss(words, i, j, maxWords, usePunctuation, gapMedian, gapStd) {
        var wordCount = j - i;
        if (wordCount < 1) return Infinity;

        var isEnd = isTrueSentenceEnd(words[j - 1]);
        if (wordCount > maxWords) {
            if (!(wordCount === maxWords + 1 && isEnd)) {
                return Infinity;
            }
        }

        var lastW = words[j - 1];
        var isLastInSeq = (j === words.length);
        var nextW = isLastInSeq ? null : words[j];

        var cleanLast = cleanWord(lastW.word);
        if (!isLastInSeq && NO_BREAK_AFTER.has(cleanLast)) {
            return 5000.0;
        }

        if (usePunctuation) {
            for (var probeK = i; probeK < j - 1; probeK++) {
                if (isTrueSentenceEnd(words[probeK])) {
                    return Infinity;
                }
            }
        }

        var totalCost = 0.0;

        // 1. Chi phí Độ dài Hình học (Parabolic Length Penalty)
        if (maxWords <= 7) {
            var targetLenShort = 2.2;
            var devShort = wordCount - targetLenShort;
            totalCost += 0.8 * (devShort * devShort);
        } else {
            var targetLen = Math.max(4.0, Math.min(maxWords, maxWords * 0.65));
            var dev = wordCount - targetLen;
            totalCost += 1.25 * (dev * dev);
        }

        // 2. Chi phí Dấu câu & Mệnh đề Mở đầu
        var hasSentenceEnd = isEnd;
        var hasClauseBreak = CLAUSE_BREAK_RE.test(lastW.word.trim());

        if (usePunctuation) {
            if (hasSentenceEnd) {
                totalCost -= 120.0;
            } else if (hasClauseBreak) {
                totalCost -= 45.0;
                var prevIsSentenceEnd = (i === 0) || isTrueSentenceEnd(words[i - 1]);
                if (prevIsSentenceEnd && wordCount <= 4) {
                    totalCost -= 65.0;
                }
                if (nextW && nextW.word && nextW.word.trim() && /^[A-ZÀ-Ỹ]/.test(nextW.word.trim())) {
                    totalCost -= 25.0;
                }
            } else {
                totalCost += 15.0;
            }
        }

        // 3. Chi phí m Học & Khoảng Lặng
        if (nextW !== null) {
            var gap = Math.max(0.0, nextW.start - lastW.end);
            if (gap >= 0.350) {
                totalCost -= Math.min(90.0, gap * 150.0);
            } else if (gap < 0.035 && !hasSentenceEnd && !hasClauseBreak) {
                totalCost += 45.0;
            }

            var zScore = (gap - gapMedian) / gapStd;
            if (zScore > 0.5) {
                totalCost -= Math.min(60.0, zScore * 12.0);
            }
        }

        // 4. Chi phí Tốc độ đọc thị giác (Reading Speed / CPS Guard)
        var chunkDur = Math.max(0.120, lastW.end - words[i].start);
        var totalChars = 0;
        for (var cIdx = i; cIdx < j; cIdx++) {
            totalChars += words[cIdx].word.trim().length;
        }
        totalChars += (wordCount - 1);
        var cps = totalChars / chunkDur;
        if (cps > 21.0) {
            totalCost += 3.0 * Math.pow(cps - 21.0, 2);
        } else if (cps < 4.0 && chunkDur > 3.0) {
            totalCost += 15.0;
        }

        // 5. Đánh giá Khối Ngắn Tự Nhiên (Natural Short-Phrase Evaluator)
        if (wordCount === 1) {
            var gapAfter1 = nextW ? (nextW.start - lastW.end) : 1.0;
            var isStandalone = VALID_STANDALONE_WORDS.has(cleanLast) || hasSentenceEnd || hasClauseBreak || (gapAfter1 >= 0.160);
            if (isStandalone) {
                totalCost -= 40.0;
            } else {
                totalCost += 250.0;
            }
        } else if (wordCount === 2) {
            var gapAfter2 = nextW ? (nextW.start - lastW.end) : 1.0;
            if (hasSentenceEnd || hasClauseBreak || (gapAfter2 >= 0.150)) {
                totalCost -= 30.0;
            }
        }

        return totalCost;
    }

    function optimalPartitionDag(words, maxWords, usePunctuation, gapMedian, gapStd) {
        var numWords = words.length;
        if (numWords === 0) return [];

        var hasInternalSplits = false;
        if (numWords > 1) {
            for (var sIdx = 0; sIdx < numWords - 1; sIdx++) {
                if (isTrueSentenceEnd(words[sIdx]) || CLAUSE_BREAK_RE.test(words[sIdx].word.trim())) {
                    hasInternalSplits = true;
                    break;
                }
            }
        }

        if (numWords <= maxWords && !hasInternalSplits) {
            return [words];
        }

        var dp = new Array(numWords + 1).fill(Infinity);
        var parent = new Array(numWords + 1).fill(-1);
        dp[0] = 0.0;

        var maxWindow = maxWords + 2;
        for (var j = 1; j <= numWords; j++) {
            var minI = Math.max(0, j - maxWindow);
            for (var i = j - 1; i >= minI; i--) {
                var cost = calculateChunkLoss(words, i, j, maxWords, usePunctuation, gapMedian, gapStd);
                if (dp[i] + cost < dp[j]) {
                    dp[j] = dp[i] + cost;
                    parent[j] = i;
                }
            }
        }

        var chunks = [];
        var curr = numWords;
        while (curr > 0) {
            var pIdx = parent[curr];
            if (pIdx < 0) {
                chunks.unshift(words.slice(0, curr));
                break;
            }
            chunks.unshift(words.slice(pIdx, curr));
            curr = pIdx;
        }

        return chunks.filter(function(c) { return c && c.length > 0; });
    }

    function formatChunkLines(chunkWords, maxLines) {
        if (!chunkWords || chunkWords.length === 0) return '';
        if (maxLines <= 1 || chunkWords.length <= 2) {
            return chunkWords.map(function(w) { return w.word.trim(); }).join(' ');
        }

        var lines = [[]];
        chunkWords.forEach(function(w, idx) {
            lines[lines.length - 1].push(w.word.trim());
            var isSentenceEnd = SENTENCE_END_RE.test(w.word.trim());
            var isNotLast = (idx < chunkWords.length - 1);
            if (isSentenceEnd && isNotLast && lines.length < maxLines) {
                lines.push([]);
            }
        });

        if (lines.length > 1) {
            return lines.map(function(l) { return l.join(' '); }).filter(Boolean).join('\n');
        }

        if (chunkWords.length >= 8 && maxLines >= 2) {
            var mid = Math.floor(chunkWords.length / 2);
            var bestSplit = mid;
            for (var offset = 1; offset < Math.max(2, Math.floor(mid / 2)); offset++) {
                var candidates = [mid + offset, mid - offset];
                for (var ci = 0; ci < candidates.length; ci++) {
                    var cand = candidates[ci];
                    if (cand > 0 && cand < chunkWords.length) {
                        if (CLAUSE_BREAK_RE.test(chunkWords[cand - 1].word.trim())) {
                            bestSplit = cand;
                            break;
                        }
                    }
                }
                if (bestSplit !== mid) break;
            }
            var line1 = chunkWords.slice(0, bestSplit).map(function(w) { return w.word.trim(); }).join(' ');
            var line2 = chunkWords.slice(bestSplit).map(function(w) { return w.word.trim(); }).join(' ');
            return line1 + '\n' + line2;
        }

        return chunkWords.map(function(w) { return w.word.trim(); }).join(' ');
    }

    function healOrphanChunks(chunks, maxWords) {
        if (!chunks || chunks.length < 2) return chunks;
        if (maxWords <= 7) return chunks;

        var healed = [];
        var i = 0;
        while (i < chunks.length) {
            var curr = chunks[i];
            var currText = curr.text.trim();
            var currWords = currText.split(/\s+/).filter(Boolean);
            var isOrphan = (currWords.length <= 2);

            if (isOrphan && healed.length > 0) {
                var cleanFirst = cleanWord(currWords[0]);
                var prev = healed[healed.length - 1];
                var prevText = prev.text.trim();
                var prevWords = prevText.split(/\s+/).filter(Boolean);
                var gap = curr.start - prev.end;

                var prevIsFinished = SENTENCE_END_RE.test(prevText);
                var hasTerminalPunct = SENTENCE_END_RE.test(currText);
                var hasClauseBreak = CLAUSE_BREAK_RE.test(currText);

                if (prevIsFinished) {
                    healed.push(curr);
                    i++;
                    continue;
                }

                var isIntentionalShort = hasClauseBreak || hasTerminalPunct || VALID_STANDALONE_WORDS.has(cleanFirst) || (gap >= 0.120);
                if (isIntentionalShort) {
                    healed.push(curr);
                    i++;
                    continue;
                }

                if ((prevWords.length + currWords.length) <= (maxWords + 2) && gap < 0.120) {
                    prev.text = (prev.text + ' ' + curr.text).trim();
                    prev.end = curr.end;
                    if (curr.words && prev.words) {
                        prev.words = prev.words.concat(curr.words);
                    }
                    i++;
                    continue;
                }

                if (prevWords.length >= 6 && gap <= 0.400) {
                    var shiftCount = Math.max(1, Math.min(2, Math.floor(prevWords.length / 2)));
                    var transferred = prevWords.slice(prevWords.length - shiftCount);
                    var newPrevWords = prevWords.slice(0, prevWords.length - shiftCount);
                    var newCurrWords = transferred.concat(currWords);

                    prev.text = newPrevWords.join(' ');
                    curr.text = newCurrWords.join(' ');
                    healed.push(curr);
                    i++;
                    continue;
                }
            }
            healed.push(curr);
            i++;
        }
        return healed;
    }

    var TextTransformer = {
        applyCase: function(blocks, mode) {
            blocks.forEach(function(b) {
                if (mode === 'upper') {
                    b.text = b.text.toUpperCase();
                } else if (mode === 'lower') {
                    b.text = b.text.toLowerCase();
                } else if (mode === 'sentence') {
                    b.text = b.text.toLowerCase().replace(/(^|[.?!]\s+)([a-zà-ỹ])/g, function(m, p1, p2) {
                        return p1 + p2.toUpperCase();
                    });
                } else if (mode === 'title') {
                    b.text = b.text.toLowerCase().replace(/\b([a-zà-ỹ])/g, function(m, p) {
                        return p.toUpperCase();
                    });
                }
            });
        },

        cleanFillers: function(blocks) {
            var rx = /\b(ờ|ừm|ừ|à|ơ|hả|hử|kiểu như|thì là mà|dạ vâng|uhm|uh|um|ah|er)\b/gi;
            var cleanedWords = 0;
            var newBlocks = [];

            blocks.forEach(function(b) {
                var original = b.text;
                var cleanText = original.replace(rx, function() {
                    cleanedWords++;
                    return '';
                }).replace(/\s+/g, ' ').trim();

                if (cleanText.length > 0) {
                    b.text = cleanText;
                    newBlocks.push(b);
                }
            });

            return {
                cleanedCount: cleanedWords,
                deletedBlocks: blocks.length - newBlocks.length,
                blocks: window.SrtParser.sanitizeBlocks(newBlocks)
            };
        },

        snapCaptions: function(blocks, maxGapMs) {
            maxGapMs = maxGapMs || 800;
            var snapped = 0;
            for (var i = 0; i < blocks.length - 1; i++) {
                var gap = blocks[i + 1].startMs - blocks[i].endMs;
                if (gap > 0 && gap <= maxGapMs) {
                    blocks[i].endMs = blocks[i + 1].startMs;
                    snapped++;
                }
            }
            return snapped;
        },

        /**
         * Knuth-Plass Dynamic Programming DAG Chunker: Tái cấu trúc chuẩn điện ảnh.
         */
        rechunkWords: function(blocks, maxWords, usePunctuation, maxLines, pauseMs) {
            maxWords = Math.max(2, parseInt(maxWords, 10) || 12);
            usePunctuation = (usePunctuation !== false);
            maxLines = Math.max(1, parseInt(maxLines, 10) || 2);
            var pauseSec = (parseInt(pauseMs, 10) || 500) / 1000.0;

            if (!blocks || blocks.length === 0) return [];
            var cleanBlocks = blocks.filter(function(b) { return b.text && b.text.trim().length > 0; });
            if (cleanBlocks.length === 0) return [];

            // 1. Thu thập toàn bộ Words với mốc thời gian nội suy chính xác từng mili-giây
            var allWords = [];
            cleanBlocks.forEach(function(b) {
                var txt = b.text.trim();
                var tokens = txt.split(/\s+/).filter(Boolean);
                if (tokens.length === 0) return;

                if (b.words && Array.isArray(b.words) && b.words.length === tokens.length) {
                    b.words.forEach(function(wObj) {
                        allWords.push({ start: wObj.start, end: wObj.end, word: wObj.word });
                    });
                } else {
                    var bStartSec = b.startMs / 1000.0;
                    var bEndSec = b.endMs / 1000.0;
                    var span = Math.max(0.06, (bEndSec - bStartSec) / tokens.length);
                    var tCurr = bStartSec;
                    tokens.forEach(function(tok) {
                        allWords.push({ start: tCurr, end: Math.min(bEndSec, tCurr + span), word: tok });
                        tCurr += span;
                    });
                }
            });

            if (allWords.length === 0) return blocks;

            // 2. Gom cụm các Utterance Segments theo nhịp nghỉ tự nhiên (pauseSec)
            var segments = [];
            var curSegWords = [allWords[0]];
            for (var w = 1; w < allWords.length; w++) {
                var wObj = allWords[w];
                if ((wObj.start - curSegWords[curSegWords.length - 1].end) > pauseSec) {
                    segments.push(curSegWords);
                    curSegWords = [wObj];
                } else {
                    curSegWords.push(wObj);
                }
            }
            if (curSegWords.length > 0) segments.push(curSegWords);

            // 3. Phân hoạch tối ưu toàn cục qua Động cơ Knuth-Plass DAG
            var rawChunks = [];
            segments.forEach(function(segWords) {
                var gMedian = 0.100, gStd = 0.050;
                if (segWords.length > 2) {
                    var gaps = [];
                    for (var gIdx = 0; gIdx < segWords.length - 1; gIdx++) {
                        gaps.push(Math.max(0.0, segWords[gIdx + 1].start - segWords[gIdx].end));
                    }
                    gaps.sort(function(a, b) { return a - b; });
                    gMedian = gaps[Math.floor(gaps.length / 2)];
                }

                var subChunks = optimalPartitionDag(segWords, maxWords, usePunctuation, gMedian, gStd);
                subChunks.forEach(function(cWords) {
                    if (!cWords || cWords.length === 0) return;
                    var formattedText = formatChunkLines(cWords, maxLines);
                    rawChunks.push({
                        start: cWords[0].start,
                        end: cWords[cWords.length - 1].end,
                        text: formattedText,
                        words: cWords
                    });
                });
            });

            // 4. Quét dọn hàn gắn mồ côi và cân bằng dòng
            var finalChunks = healOrphanChunks(rawChunks, maxWords);

            // 5. Chốt chặn CPS Guard (Reading Speed <= 22 chars/sec) & Chống trùng lấn
            var SAFE_GAP_SEC = 0.005;
            var MIN_DURATION = 0.120;
            var MAX_READABLE_CPS = 22.0;

            for (var f = 0; f < finalChunks.length; f++) {
                var currC = finalChunks[f];
                var hasNext = (f < finalChunks.length - 1);
                var nxtStart = hasNext ? finalChunks[f + 1].start : (currC.end + 1.0);

                var charLen = currC.text.trim().length;
                var curDur = Math.max(0.05, currC.end - currC.start);
                var currentCps = charLen / curDur;

                if (currentCps > MAX_READABLE_CPS) {
                    var targetDur = charLen / MAX_READABLE_CPS;
                    var availableEnd = Math.min(nxtStart - SAFE_GAP_SEC, currC.start + targetDur);
                    currC.end = Math.max(currC.end, availableEnd);
                }

                if (hasNext) {
                    var nxtC = finalChunks[f + 1];
                    if (currC.end >= nxtC.start) {
                        if ((nxtC.start - currC.start) >= MIN_DURATION) {
                            currC.end = Math.max(currC.start + MIN_DURATION, nxtC.start - SAFE_GAP_SEC);
                        } else {
                            nxtC.start = currC.end + SAFE_GAP_SEC;
                            if (nxtC.end <= nxtC.start) nxtC.end = nxtC.start + MIN_DURATION;
                        }
                    }
                }
            }

            // 6. Đóng gói danh sách Subtitle Blocks chuẩn Premiere CEP
            var newBlocks = [];
            finalChunks.forEach(function(c, idx) {
                var sMs = Math.round(c.start * 1000);
                var eMs = Math.round(c.end * 1000);
                if ((eMs - sMs) >= 80 && c.text.trim()) {
                    newBlocks.push({
                        id: idx + 1,
                        startMs: sMs,
                        endMs: eMs,
                        text: c.text.trim()
                    });
                }
            });

            return window.SrtParser.sanitizeBlocks(newBlocks);
        },

        syncDocTextToBlocks: function(rawDocText, existingBlocks) {
            var content = (rawDocText || '').trim();
            if (!content) return [];

            var lines = content.split(/\n+/).map(function(l) { return l.trim(); }).filter(Boolean);
            if (lines.length === 0) return [];

            if (/\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}/.test(content)) {
                var srtParsed = window.SrtParser.parseSrtText(content);
                if (srtParsed && srtParsed.length > 0) return srtParsed;
            }

            if (existingBlocks && existingBlocks.length === lines.length) {
                var syncedBlocks = JSON.parse(JSON.stringify(existingBlocks));
                for (var i = 0; i < lines.length; i++) {
                    syncedBlocks[i].text = lines[i];
                }
                return window.SrtParser.sanitizeBlocks(syncedBlocks);
            }

            var startMs = 0;
            var endMs = 5000;
            if (existingBlocks && existingBlocks.length > 0) {
                startMs = existingBlocks[0].startMs;
                endMs = existingBlocks[existingBlocks.length - 1].endMs;
            }
            var totalDur = Math.max(1000, endMs - startMs);
            var totalChars = lines.reduce(function(acc, l) { return acc + l.length; }, 0) || 1;

            var newBlocks = [];
            var curS = startMs;
            lines.forEach(function(line, idx) {
                var span = Math.max(300, Math.round(totalDur * (line.length / totalChars)));
                var curE = (idx === lines.length - 1) ? endMs : Math.min(endMs, curS + span);
                newBlocks.push({
                    id: idx + 1,
                    startMs: curS,
                    endMs: Math.max(curS + 100, curE),
                    text: line
                });
                curS = curE;
            });

            return window.SrtParser.sanitizeBlocks(newBlocks);
        }
    };

    window.TextTransformer = TextTransformer;
})(window);