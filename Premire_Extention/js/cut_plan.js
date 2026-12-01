/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * CutPlan Module: Tính điểm cắt theo đúng luật của tab Dựng phim trong app
 * (LocalCutProcessor.calculate_segments ở src/services/autoedit/timeline_engine.py),
 * để cùng kịch bản thì extension và app chia ra cùng một bộ clip. Mọi toạ độ tính bằng frame như bên Python.
 */
(function(window) {
    'use strict';

    function randInt(min, max) {
        return min + Math.floor(Math.random() * (max - min + 1));
    }

    // round() của Python làm tròn nửa về số chẵn (round(2.5) = 2); Math.round thì lên 3, lệch 1 frame đệm
    function roundHalfEven(x) {
        var r = Math.round(x);
        return (Math.abs(x % 1) === 0.5 && r % 2 !== 0) ? r - 1 : r;
    }

    // blocks: [{startMs, endMs}] đã sắp theo thời gian. Trả về các đoạn giữ lại [{inF, outF}], mỗi đoạn là một clip.
    function planCutChunks(blocks, opt) {
        var fps = opt.fps;
        var padIn = Math.max(0, roundHalfEven(fps * opt.padInMs / 1000));
        var padOut = Math.max(0, roundHalfEven(fps * opt.padOutMs / 1000));
        var pickInt = opt.randInt || randInt;

        // "Ngẫu nhiên" bên Python dùng random.randint không cố định hạt giống, nên mỗi lần chạy mỗi khác: giữ nguyên hành vi đó
        function getTarget() {
            if (opt.pacing === 'fixed') return opt.pacingExact;
            if (opt.pacing === 'random') return pickInt(opt.pacingMin, opt.pacingMax);
            if (opt.pacing === 'always') return 1;
            return Infinity;
        }

        var chunks = [];
        var current = [];
        var count = 0;
        var target = getTarget();
        for (var i = 0; i < blocks.length; i++) {
            var inF = Math.max(0, roundHalfEven(blocks[i].startMs / 1000 * fps) - padIn);
            var b = { inF: inF, outF: Math.max(inF + 1, roundHalfEven(blocks[i].endMs / 1000 * fps) + padOut) };
            if (current.length === 0) {
                current.push(b);
                count = 1;
                continue;
            }
            var last = current[current.length - 1];
            var hasGap = b.inF > last.outF;
            if (hasGap && opt.removeSilence) {
                chunks.push(current);
                current = [b];
                count = 1;
                target = getTarget();
                continue;
            }
            // Hai câu chồng nhau sau khi đệm thì chia đôi phần chồng
            if (last.outF >= b.inF) {
                var mid = Math.floor((last.outF + b.inF) / 2);
                last.outF = mid;
                b.inF = mid;
            }
            if (count >= target) {
                chunks.push(current);
                current = [b];
                count = 1;
                target = getTarget();
            } else {
                current.push(b);
                count++;
            }
        }
        if (current.length) chunks.push(current);

        return chunks.map(function(c) { return { inF: c[0].inF, outF: c[c.length - 1].outF }; });
    }

    // In = đầu đoạn thoại sau khoảng lặng, Out = cuối đoạn thoại trước khoảng lặng, Giao = chỗ hai đoạn nối liền nhau.
    // gaps là khoảng lặng giữa các đoạn (chưa gồm phần trước đoạn đầu và sau đoạn cuối vì phụ thuộc phạm vi sequence).
    function planCutPoints(chunks, flags) {
        var cuts = [];
        var gaps = [];
        for (var i = 0; i < chunks.length; i++) {
            var c = chunks[i];
            var prev = chunks[i - 1];
            var next = chunks[i + 1];
            if (!prev || c.inF > prev.outF) {
                if (flags.cutIn) cuts.push(c.inF);
            } else if (flags.cutMerged) {
                cuts.push(c.inF);
            }
            if (!next || next.inF > c.outF) {
                if (flags.cutOut) cuts.push(c.outF);
                if (next) gaps.push({ inF: c.outF, outF: next.inF });
            }
        }
        cuts.sort(function(a, b) { return a - b; });
        var unique = cuts.filter(function(f, idx) { return idx === 0 || f !== cuts[idx - 1]; });
        return { cutFrames: unique, gapFrames: gaps };
    }

    window.CutPlan = { planCutChunks: planCutChunks, planCutPoints: planCutPoints };
})(window);
