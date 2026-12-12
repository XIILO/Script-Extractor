//! Rust port of src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag
//! (src/processors/chunk_builder.py:408), inlining `_calculate_chunk_loss` plus the punctuation
//! classifier (src/processors/punctuation.py) and the word lists (src/processors/lexicon.py) it
//! depends on. The Python call site only reaches this build when `envelope is None`; the acoustic
//! path (numpy RMS valleys) stays in Python.
//!
//! Check it with:  fast-anything verify src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag

use pyo3::exceptions::PyNotImplementedError;
use pyo3::prelude::*;
use pyo3::types::PyList;
use std::collections::HashSet;

// --- Dấu câu: bản sao đúng của src/processors/punctuation.py -------------------------------

const SENTENCE_END_CHARS: &[char] = &[
    '\u{2e}', '\u{3f}', '\u{21}', '\u{2026}', '\u{3002}', '\u{ff1f}', '\u{ff01}', '\u{61f}',
    '\u{964}', '\u{965}', '\u{203d}', '\u{2049}', '\u{2048}',
];

const CLAUSE_BREAK_CHARS: &[char] = &[
    '\u{2c}', '\u{3b}', '\u{3a}', '\u{2014}', '\u{2013}', '\u{2015}', '\u{ff0c}', '\u{ff1b}',
    '\u{ff1a}', '\u{3001}', '\u{60c}', '\u{61b}',
];

const CLOSING_WRAPPERS: &[char] = &[
    '\u{22}', '\u{27}', '\u{29}', '\u{5d}', '\u{7d}', '\u{3e}', '\u{bb}', '\u{201d}',
    '\u{2019}', '\u{300d}', '\u{300f}', '\u{3011}', '\u{300b}', '\u{3009}', '\u{203a}',
    '\u{3015}',
];

/// Mọi ký tự có `unicodedata.category()` là `Pe` hoặc `Pf` (sinh từ chính Python của dự án).
const PE_PF: &[char] = &[
    '\u{29}', '\u{5d}', '\u{7d}', '\u{bb}', '\u{f3b}', '\u{f3d}', '\u{169c}', '\u{2019}',
    '\u{201d}', '\u{203a}', '\u{2046}', '\u{207e}', '\u{208e}', '\u{2309}', '\u{230b}',
    '\u{232a}', '\u{2769}', '\u{276b}', '\u{276d}', '\u{276f}', '\u{2771}', '\u{2773}',
    '\u{2775}', '\u{27c6}', '\u{27e7}', '\u{27e9}', '\u{27eb}', '\u{27ed}', '\u{27ef}',
    '\u{2984}', '\u{2986}', '\u{2988}', '\u{298a}', '\u{298c}', '\u{298e}', '\u{2990}',
    '\u{2992}', '\u{2994}', '\u{2996}', '\u{2998}', '\u{29d9}', '\u{29db}', '\u{29fd}',
    '\u{2e03}', '\u{2e05}', '\u{2e0a}', '\u{2e0d}', '\u{2e1d}', '\u{2e21}', '\u{2e23}',
    '\u{2e25}', '\u{2e27}', '\u{2e29}', '\u{2e56}', '\u{2e58}', '\u{2e5a}', '\u{2e5c}',
    '\u{3009}', '\u{300b}', '\u{300d}', '\u{300f}', '\u{3011}', '\u{3015}', '\u{3017}',
    '\u{3019}', '\u{301b}', '\u{301e}', '\u{301f}', '\u{fd3e}', '\u{fe18}', '\u{fe36}',
    '\u{fe38}', '\u{fe3a}', '\u{fe3c}', '\u{fe3e}', '\u{fe40}', '\u{fe42}', '\u{fe44}',
    '\u{fe48}', '\u{fe5a}', '\u{fe5c}', '\u{fe5e}', '\u{ff09}', '\u{ff3d}', '\u{ff5d}',
    '\u{ff60}', '\u{ff63}',
];

// --- Từ điển: bản sao đúng của src/processors/lexicon.py (đã sắp xếp để binary_search) ------

const NO_BREAK_WORDS: &[&str] = &[
    "a", "about", "after", "although", "an", "and", "as", "at", "because", "between", "but", "by",
    "bị", "bởi", "cho", "chỉ", "chớ", "các", "cái", "cùng", "cũng", "của", "cứ", "cực kỳ", "do",
    "dưới", "extremely", "for", "from", "giữa", "hay", "her", "his", "hoặc", "hãy", "hơn", "if",
    "in", "into", "its", "khi", "lúc", "lại", "more", "most", "my", "mà", "mọi", "mỗi", "một",
    "như", "nhưng", "những", "nên", "nếu", "of", "on", "or", "our", "over", "pretty", "quite",
    "quá", "really", "rất", "rồi", "sau", "since", "so", "song", "sẽ", "than", "that", "the",
    "their", "theo", "these", "this", "those", "thì", "thật", "to", "too", "toàn bộ", "trong",
    "trên", "trước", "tuy", "tại", "tất cả", "từ", "từng", "under", "up", "very", "và", "vào",
    "vì", "vẫn", "về", "với", "when", "where", "while", "with", "without", "yet", "your", "đang",
    "đã", "được", "đến", "để", "đừng", "ở",
];

const VALID_STANDALONE_WORDS: &[&str] = &[
    "absolutely", "bingo", "bravo", "bye", "chuẩn", "chào", "cool", "có", "dạ", "dừng", "exactly",
    "goodbye", "hello", "hey", "hi", "khoan", "không", "kìa", "look", "never", "nhìn", "no",
    "nope", "oh", "ok", "okay", "ouch", "right", "stop", "sure", "thanks", "thôi", "tuyệt", "uh",
    "vâng", "wait", "wow", "wrong", "yeah", "yep", "yes", "đúng", "được", "ơi", "ừ",
];

const ABBREVIATIONS: &[&str] = &[
    "approx", "bà", "co", "cô", "dr", "eg", "etc", "fig", "ie", "inc", "jr", "ltd", "mr", "mrs",
    "ms", "no", "prof", "sr", "st", "tbsp", "th", "tp", "tsp", "tx", "uk", "usa", "vn", "vol",
    "vs", "vv", "ô", "ông",
];

// --- Bản sao ngữ nghĩa chuỗi của Python ----------------------------------------------------

/// `str.isspace()` của Python: giống White_Space của Rust nhưng tính thêm `\x1c`-`\x1f`.
#[inline]
fn py_isspace(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

#[inline]
fn py_strip(s: &str) -> &str {
    s.trim_matches(py_isspace)
}

/// Ký tự mà `re.UNICODE` coi là `\w`.
#[inline]
fn is_word_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// `_NON_ALNUM_RE.sub("", s).lower()`
fn strip_non_word_lower(s: &str) -> String {
    s.chars()
        .filter(|c| is_word_char(*c))
        .flat_map(|c| c.to_lowercase())
        .collect()
}

/// `re.match(r"^(?:[a-z]\.){2,}$", s, re.IGNORECASE)`: `$` của Python còn khớp trước `\n` cuối.
fn is_multi_abbrev(s: &str) -> bool {
    let core = s.strip_suffix('\n').unwrap_or(s);
    let chars: Vec<char> = core.chars().collect();
    if chars.len() < 4 || chars.len() % 2 != 0 {
        return false;
    }
    chars
        .chunks_exact(2)
        .all(|pair| pair[0].is_ascii_alphabetic() && pair[1] == '.')
}

/// `punctuation.strip_closing_wrappers`
fn strip_closing_wrappers(token: &str) -> &str {
    let mut s = py_strip(token);
    loop {
        let Some(last) = s.chars().next_back() else {
            break;
        };
        if CLOSING_WRAPPERS.contains(&last) || PE_PF.contains(&last) {
            s = &s[..s.len() - last.len_utf8()];
            s = s.trim_end_matches(py_isspace);
        } else {
            break;
        }
    }
    s
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Boundary {
    None,
    Sentence,
    Clause,
}

/// `punctuation.classify_token_boundary`
fn classify_token_boundary(token: &str) -> Boundary {
    let core = strip_closing_wrappers(token);
    let Some(ch) = core.chars().next_back() else {
        return Boundary::None;
    };

    if SENTENCE_END_CHARS.contains(&ch) {
        if ch == '.' {
            let stem = &core[..core.len() - 1];
            if stem.is_empty() {
                return Boundary::None;
            }
            if is_multi_abbrev(core) {
                return Boundary::None;
            }
            let mut stem_chars = stem.chars();
            if stem_chars.next().is_some() && stem_chars.next().is_none() && stem.chars().all(char::is_alphabetic) {
                return Boundary::None;
            }
            let clean_stem = strip_non_word_lower(stem);
            if ABBREVIATIONS.binary_search(&clean_stem.as_str()).is_ok() {
                return Boundary::None;
            }
        }
        return Boundary::Sentence;
    }

    if CLAUSE_BREAK_CHARS.contains(&ch) {
        return Boundary::Clause;
    }

    Boundary::None
}

// --- Dữ liệu từ đã tách ---------------------------------------------------------------

struct Token {
    text: String,
    start: f64,
    end: f64,
}

// --- ChunkBuilder._calculate_chunk_loss -------------------------------------------------

#[allow(clippy::too_many_arguments)]
fn chunk_loss(
    tokens: &[Token],
    i: usize,
    j: usize,
    max_words: i64,
    acoustic_pause_indices: &HashSet<i64>,
    use_punctuation: bool,
    gap_median: f64,
    gap_std: f64,
    prefix_char_lens: &[i64],
    prefix_sent_end: &[i64],
    sent_end_flags: &[bool],
    clause_flags: &[bool],
    clean_words: &[String],
    max_chars_total: Option<i64>,
    max_cps: f64,
    min_duration_sec: f64,
    max_duration_sec: Option<f64>,
) -> f64 {
    const INF: f64 = f64::INFINITY;

    let word_count = j - i;
    if word_count < 1 {
        return INF;
    }
    let word_count_i = word_count as i64;

    let last_w = &tokens[j - 1];
    let has_sentence_end = sent_end_flags[j - 1];
    let has_clause_break = clause_flags[j - 1];
    if word_count_i > max_words
        && !(word_count_i == max_words + 1 && (has_sentence_end || has_clause_break))
    {
        return INF;
    }

    let total_chars = (prefix_char_lens[j] - prefix_char_lens[i]) + (word_count_i - 1);
    if let Some(limit) = max_chars_total {
        if word_count > 1 && total_chars > limit {
            return INF;
        }
    }

    let is_last_in_sequence = j == tokens.len();
    let next_w = if is_last_in_sequence { None } else { Some(&tokens[j]) };

    let clean_last = clean_words[j - 1].as_str();
    if !is_last_in_sequence
        && NO_BREAK_WORDS.binary_search(&clean_last).is_ok()
        && !(has_sentence_end || clause_flags[j - 1])
    {
        return 5000.0;
    }

    if use_punctuation && prefix_sent_end[j - 1] - prefix_sent_end[i] > 0 {
        return INF;
    }

    if use_punctuation
        && i > 0
        && (sent_end_flags[i] || clause_flags[i])
        && !(sent_end_flags[i - 1] || clause_flags[i - 1])
    {
        return 5000.0;
    }

    if use_punctuation
        && word_count >= 2
        && (sent_end_flags[j - 2] || clause_flags[j - 2])
        && !(sent_end_flags[j - 1] || clause_flags[j - 1])
    {
        return 5000.0;
    }

    let mut total_cost = 0.0f64;

    if max_words <= 7 {
        let dev = word_count as f64 - 2.2;
        total_cost += 0.8 * (dev * dev);
    } else {
        let mw = max_words as f64;
        let target_len = 4.0f64.max(mw.min(mw * 0.65));
        let dev = word_count as f64 - target_len;
        total_cost += 1.25 * (dev * dev);
    }

    if use_punctuation {
        if has_sentence_end {
            total_cost -= 120.0;
        } else if has_clause_break {
            total_cost -= 45.0;
            let prev_is_sentence_end = i == 0 || sent_end_flags[i - 1];
            if prev_is_sentence_end && word_count <= 4 {
                total_cost -= 65.0;
            }
            if let Some(nw) = next_w {
                let trimmed = py_strip(&nw.text);
                if let Some(first) = trimmed.chars().next() {
                    if first.is_uppercase() {
                        total_cost -= 25.0;
                    }
                }
            }
        } else {
            total_cost += 15.0;
        }
    }

    if let Some(nw) = next_w {
        let gap = (nw.start - last_w.end).max(0.0);
        let global_split_idx = (j - 1) as i64;
        if acoustic_pause_indices.contains(&global_split_idx) {
            total_cost -= 55.0;
        }
        if gap >= 0.350 {
            total_cost -= 90.0f64.min(gap * 150.0);
        } else if gap < 0.035 && !(has_sentence_end || has_clause_break) {
            total_cost += 45.0;
        }

        let z_score = (gap - gap_median) / gap_std;
        if z_score > 0.5 {
            total_cost -= 60.0f64.min(z_score * 12.0);
        }
    }

    let chunk_dur = 0.120f64.max(last_w.end - tokens[i].start);
    let cps = total_chars as f64 / chunk_dur;
    if cps > max_cps {
        let over = cps - max_cps;
        total_cost += 3.0 * (over * over);
    } else if cps < 4.0 && chunk_dur > 3.0 {
        total_cost += 15.0;
    }
    if let Some(max_dur) = max_duration_sec {
        if word_count > 1 && chunk_dur > max_dur {
            if chunk_dur > max_dur * 1.25 {
                return INF;
            }
            total_cost += 400.0 * (chunk_dur - max_dur);
        }
    }
    if chunk_dur < min_duration_sec && !has_sentence_end && !is_last_in_sequence {
        total_cost += 25.0;
    }

    let gap_after = match next_w {
        Some(nw) => nw.start - last_w.end,
        None => 1.0,
    };
    if word_count == 1 {
        let is_acoustic_cut =
            acoustic_pause_indices.contains(&((j - 1) as i64)) || gap_after >= 0.160;
        let gap_before = if i > 0 { tokens[i].start - tokens[i - 1].end } else { 1.0 };
        let left_pause = i > 0
            && (acoustic_pause_indices.contains(&((i - 1) as i64)) || gap_before >= 0.160);
        let left_natural = i == 0 || sent_end_flags[i - 1] || clause_flags[i - 1] || left_pause;
        let lexical = VALID_STANDALONE_WORDS.binary_search(&clean_last).is_ok()
            || has_sentence_end
            || has_clause_break;
        let is_standalone = (left_natural && lexical) || (left_pause && is_acoustic_cut);
        if is_standalone {
            total_cost -= 40.0;
        } else {
            total_cost += 250.0;
        }
    } else if word_count == 2 {
        let is_acoustic_cut =
            acoustic_pause_indices.contains(&((j - 1) as i64)) || gap_after >= 0.150;
        if has_sentence_end || has_clause_break || is_acoustic_cut {
            total_cost -= 30.0;
        }
    }

    total_cost
}

// --- Điểm vào -------------------------------------------------------------------------

#[pyfunction]
#[pyo3(signature = (words, max_words, acoustic_pause_indices, envelope, use_punctuation, gap_median = 0.1, gap_std = 0.05, max_chars_total = None, max_cps = 21.0, min_duration_sec = 0.12, max_duration_sec = None))]
fn _optimal_partition_dag(
    py: Python<'_>,
    words: &Bound<'_, PyAny>,
    max_words: i64,
    acoustic_pause_indices: HashSet<i64>,
    envelope: &Bound<'_, PyAny>,
    use_punctuation: bool,
    gap_median: f64,
    gap_std: f64,
    max_chars_total: Option<i64>,
    max_cps: f64,
    min_duration_sec: f64,
    max_duration_sec: Option<f64>,
) -> PyResult<Py<PyAny>> {
    if !envelope.is_none() {
        return Err(PyNotImplementedError::new_err(
            "the Rust port only covers envelope=None; keep the acoustic path in Python",
        ));
    }

    let mut tokens: Vec<Token> = Vec::new();
    let mut objects: Vec<Py<PyAny>> = Vec::new();
    for item in words.try_iter()? {
        let item = item?;
        tokens.push(Token {
            text: item.getattr("word")?.extract()?,
            start: item.getattr("start")?.extract()?,
            end: item.getattr("end")?.extract()?,
        });
        objects.push(item.unbind());
    }

    let num_words = tokens.len();
    if num_words == 0 {
        return Ok(PyList::empty(py).into_any().unbind());
    }

    let sent_end_flags: Vec<bool> = tokens
        .iter()
        .map(|t| classify_token_boundary(&t.text) == Boundary::Sentence)
        .collect();
    let clause_flags: Vec<bool> = tokens
        .iter()
        .map(|t| classify_token_boundary(&t.text) == Boundary::Clause)
        .collect();

    let has_internal_splits = (0..num_words.saturating_sub(1)).any(|k| {
        acoustic_pause_indices.contains(&(k as i64)) || sent_end_flags[k] || clause_flags[k]
    });
    let total_raw_chars: i64 = tokens
        .iter()
        .map(|t| py_strip(&t.text).chars().count() as i64)
        .sum::<i64>()
        + (num_words as i64 - 1).max(0);
    let exceeds_chars = max_chars_total.is_some_and(|limit| total_raw_chars > limit);
    let exceeds_dur =
        max_duration_sec.is_some_and(|limit| tokens[num_words - 1].end - tokens[0].start > limit);
    if (num_words as i64) <= max_words && !has_internal_splits && !exceeds_chars && !exceeds_dur {
        let all: Vec<Py<PyAny>> = objects.iter().map(|o| o.clone_ref(py)).collect();
        let inner = PyList::new(py, all)?.into_any().unbind();
        return Ok(PyList::new(py, [inner])?.into_any().unbind());
    }

    let mut dp = vec![f64::INFINITY; num_words + 1];
    let mut parent = vec![-1i64; num_words + 1];
    dp[0] = 0.0;

    let mut prefix_char_lens = vec![0i64; num_words + 1];
    let mut prefix_sent_end = vec![0i64; num_words + 1];
    for (idx, token) in tokens.iter().enumerate() {
        prefix_char_lens[idx + 1] =
            prefix_char_lens[idx] + py_strip(&token.text).chars().count() as i64;
        prefix_sent_end[idx + 1] = prefix_sent_end[idx] + i64::from(sent_end_flags[idx]);
    }
    let clean_words: Vec<String> = tokens
        .iter()
        .map(|t| strip_non_word_lower(&t.text))
        .collect();

    let max_window = max_words + 2;
    for j in 1..=num_words {
        let min_i = (j as i64 - max_window).max(0) as usize;
        if min_i >= j {
            continue;
        }
        for i in (min_i..j).rev() {
            let cost = chunk_loss(
                &tokens,
                i,
                j,
                max_words,
                &acoustic_pause_indices,
                use_punctuation,
                gap_median,
                gap_std,
                &prefix_char_lens,
                &prefix_sent_end,
                &sent_end_flags,
                &clause_flags,
                &clean_words,
                max_chars_total,
                max_cps,
                min_duration_sec,
                max_duration_sec,
            );
            if dp[i] + cost < dp[j] {
                dp[j] = dp[i] + cost;
                parent[j] = i as i64;
            }
        }
    }

    let mut chunks: Vec<(usize, usize)> = Vec::new();
    let mut curr = num_words;
    while curr > 0 {
        let prev = parent[curr];
        if prev < 0 {
            chunks.insert(0, (0, curr));
            break;
        }
        chunks.insert(0, (prev as usize, curr));
        curr = prev as usize;
    }

    let mut outer: Vec<Py<PyAny>> = Vec::with_capacity(chunks.len());
    for (start, end) in chunks {
        if start >= end {
            continue;
        }
        let chunk: Vec<Py<PyAny>> = objects[start..end]
            .iter()
            .map(|o| o.clone_ref(py))
            .collect();
        outer.push(PyList::new(py, chunk)?.into_any().unbind());
    }

    Ok(PyList::new(py, outer)?.into_any().unbind())
}

#[pymodule]
fn fa_src_processors_chunk_builder_chunkbuilder__optimal_partition_dag(
    m: &Bound<'_, PyModule>,
) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(_optimal_partition_dag, m)?)?;
    Ok(())
}
