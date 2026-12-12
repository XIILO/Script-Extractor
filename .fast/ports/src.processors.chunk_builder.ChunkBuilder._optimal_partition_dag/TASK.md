# Port `src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag` to Rust

You're in a Rust crate fast-anything generated for this: `D:\Apps\Development\py_projects\Speech-To-Text-Ctranslate2_GPU\.fast\ports\src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag`.
Write `_optimal_partition_dag` in `src/lib.rs` so it behaves **exactly** like the Python below, and runs fast.
Only edit files in this folder. Don't touch the Python project.

## The original (src/processors/chunk_builder.py:408)

```python
    @staticmethod
    def _optimal_partition_dag(
        words: List[Word],
        max_words: int,
        acoustic_pause_indices: set[int],
        envelope: Optional[AcousticEnvelope],
        use_punctuation: bool,
        gap_median: float = 0.100,
        gap_std: float = 0.050,
        max_chars_total: Optional[int] = None,
        max_cps: float = 21.0,
        min_duration_sec: float = 0.120,
        max_duration_sec: Optional[float] = None,
    ) -> List[List[Word]]:
        """
        [Knuth-Plass Dynamic Programming DAG Chunker]:
        Tìm đường đi ngắn nhất toàn cục qua Đồ thị Có Hướng Không Chu Trình, đảm bảo tối ưu toán học.
        """
        num_words = len(words)
        if num_words == 0:
            return []

        # Tính sẵn thuộc tính từng từ 1 lần: DP gọi hàm chi phí O(N·max_words) lần
        sent_end_flags = [ChunkBuilder._is_true_sentence_end(w) for w in words]
        clause_flags = [is_clause_break_token(w.word) for w in words]

        # Vẫn chạy DP khi khối ngắn hơn max_words nếu bên trong có điểm ngắt âm học hoặc dấu câu,
        # để giữ được các câu ngắn 1-3 từ (câu chào, thán từ) thành khối riêng
        has_internal_splits = any(
            k in acoustic_pause_indices or sent_end_flags[k] or clause_flags[k]
            for k in range(num_words - 1)
        )
        total_raw_chars = sum(len(w.word.strip()) for w in words) + max(0, num_words - 1)
        exceeds_chars = max_chars_total is not None and total_raw_chars > max_chars_total
        exceeds_dur = max_duration_sec is not None and (words[-1].end - words[0].start) > max_duration_sec
        if num_words <= max_words and not has_internal_splits and not exceeds_chars and not exceeds_dur:
            return [words]

        dp = [float('inf')] * (num_words + 1)
        parent = [-1] * (num_words + 1)
        dp[0] = 0.0

        prefix_char_lens = [0] * (num_words + 1)
        prefix_sent_end = [0] * (num_words + 1)
        for idx, w in enumerate(words):
            prefix_char_lens[idx + 1] = prefix_char_lens[idx] + len(w.word.strip())
            prefix_sent_end[idx + 1] = prefix_sent_end[idx] + sent_end_flags[idx]
        clean_words = [STRIP_NON_WORD_RE.sub('', w.word).lower() for w in words]

        max_window = max_words + 2
        for j in range(1, num_words + 1):
            min_i = max(0, j - max_window)
            for i in range(j - 1, min_i - 1, -1):
                cost = ChunkBuilder._calculate_chunk_loss(
                    words=words,
                    i=i,
                    j=j,
                    max_words=max_words,
                    acoustic_pause_indices=acoustic_pause_indices,
                    envelope=envelope,
                    use_punctuation=use_punctuation,
                    gap_median=gap_median,
                    gap_std=gap_std,
                    prefix_char_lens=prefix_char_lens,
                    prefix_sent_end=prefix_sent_end,
                    sent_end_flags=sent_end_flags,
                    clause_flags=clause_flags,
                    clean_words=clean_words,
                    max_chars_total=max_chars_total,
                    max_cps=max_cps,
                    min_duration_sec=min_duration_sec,
                    max_duration_sec=max_duration_sec,
                )
                if dp[i] + cost < dp[j]:
                    dp[j] = dp[i] + cost
                    parent[j] = i

        # Truy vết ngược (Backtracking)
        chunks: List[List[Word]] = []
        curr = num_words
        while curr > 0:
            prev = parent[curr]
            if prev < 0:
                # Fallback an toàn nếu xảy ra ngắt quãng đồ thị ngoài dự kiến
                chunks.insert(0, words[:curr])
                break
            chunks.insert(0, words[prev:curr])
            curr = prev

        return [c for c in chunks if c]
```

## Real calls

fast-anything recorded 400 real calls (out of 16,000 while the app ran). A few:

```
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=13901.8, end=13902.16, word="Bên", probability…
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=11774.25, end=11774.614, word="Video", probabi…
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=2849.25, end=2849.496, word="Chào", probabilit…
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=10465.3, end=10465.66, word="Bên", probability…
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=11600.25, end=11600.613636363636, word="Video"…
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=13366.35, end=13366.664285714289, word="今", pr…
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=4170.85, end=4171.17, word="Đoạn", probability…
_optimal_partition_dag(acoustic_pause_indices=set(), envelope=None, gap_median=0.0, gap_std=0.04, max_chars_t…  ->  [[Word(start=11535.0, end=11535.364, word="Video", probabil…
```

100 more recorded calls are held out: verify checks them too and reports a mismatch there without the values.

## Rules

- Same result for every input, edge cases included: empty input, zero, negatives, NaN and infinity, non-ASCII text, very long input. verify tests these too.
- Python `str` indexes by Unicode code point: use `.chars()` (or bytes only after checking `is_ascii()`).
- Python ints don't overflow. `i64` is fine unless the recorded values are bigger.
- Floats must match within 1e-9 of their size (or of the largest value in the same list), and zeros keep their sign: -0.0 is not 0.0. Keep the same order of float operations.
- `.sum()` of an empty float iterator is -0.0 in Rust: start float sums with `fold(0.0, |a, x| a + x)`.
- `str.split()` splits on everything `str.isspace()` accepts, which is four characters more than Rust's `split_whitespace`: `\x1c`-`\x1f` are whitespace in Python and not in Rust. Where the original splits, split on `c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)`.
- `round(x, n)` rounds the exact binary value with ties to even (`0.3125` rounds to `0.312`, not `0.313`), while `(x * 1000.0).round()` breaks ties away from zero: use `round_ties_even()` on the scaled value, or format with `:.n` and parse it back.
- Where Python raises, raise too (`PyValueError::new_err(...)`, `PyKeyError`, ...).
- Make it fast: no needless allocation or cloning, borrow inputs, `with_capacity`, fast paths for common cases.
- std only, unless a crate clearly pays off. Keep the function and module names as they are.

## Check

Run `cargo check` here. Then fast-anything builds the crate in release mode and replays all 500 recorded calls against it
(`fast-anything verify src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag`).
