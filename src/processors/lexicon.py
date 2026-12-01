# -*- coding: utf-8 -*-
"""
Danh sách từ dùng khi chọn chỗ ngắt khối phụ đề, dùng chung cho ChunkBuilder (DP) và AcousticAligner (nhịp thở).

Trước đây mỗi bộ ngắt giữ 1 bản riêng và đã lệch nhau (~20 từ mỗi bên: DP thiếu "and/but/because/mỗi/từng",
nhịp thở thiếu "very/my/your/too"), nên cùng 1 câu mà 2 chế độ ngắt khác luật. Sửa danh sách ở đây là đủ.
Dấu câu nằm riêng ở src.processors.punctuation.
"""

# Không để đứng cuối khối: từ nối / giới từ / mạo từ / lượng từ / bổ nghĩa đứng trước, người đọc mất mạch câu.
# Chữ đó mang dấu câu (vd "đẹp hơn.", "set it up.") thì vẫn được đứng cuối: bộ ngắt tự xét dấu câu trước.
NO_BREAK_WORDS = frozenset({
    # Tiếng Việt
    "và", "của", "những", "các", "một", "rất", "quá", "cực kỳ", "thật", "đến", "ở",
    "cho", "với", "tại", "từ", "vào", "như", "được", "bị", "do", "bởi", "để", "thì",
    "mà", "nhưng", "tuy", "nếu", "hoặc", "hay", "vì", "nên", "song", "rồi", "khi",
    "lúc", "trong", "trên", "dưới", "giữa", "sau", "trước", "cùng", "về", "theo",
    "đang", "đã", "sẽ", "cũng", "vẫn", "chỉ", "lại", "cứ", "hãy", "đừng", "chớ",
    "mỗi", "từng", "mọi", "toàn bộ", "tất cả", "hơn",
    "cái",  # loại từ luôn đi với chữ sau ("cái gì", "cái app"): đứng cuối khối là treo vế (IMG_3733)
    # Tiếng Anh
    "the", "a", "an", "of", "to", "in", "for", "on", "with", "at", "by", "from", "up",
    "about", "into", "over", "after", "under", "between", "without",
    "this", "that", "these", "those", "my", "your", "his", "her", "its", "our", "their",
    "very", "too", "really", "quite", "extremely", "pretty", "more", "most",
    "and", "but", "or", "so", "yet", "because", "although", "since", "while", "where", "when", "if",
    "than", "as",
})

# Từ nối dẫn tới vế sau: tuyệt đối không đứng cuối khối (nhịp thở phạt rất nặng, mạnh hơn NO_BREAK_WORDS)
FORWARD_CONNECTORS = frozenset({
    "than", "as", "to", "for", "with", "in", "on", "at", "by", "of", "from", "about",
    "into", "and", "but", "or", "so", "because", "if", "when", "where", "while",
    "và", "của", "để", "thì", "mà", "nhưng", "với", "cho", "tại", "từ", "vào", "như", "hơn",
})

# Từ chỉ định / tình thái bám vào từ phía trước: không mở khối mới bằng các từ này
POST_DEPENDENT_WORDS = frozenset({
    "này", "nọ", "kia", "đó", "đấy", "ấy", "nào", "gì", "sao", "vậy", "thế",
    "nhỉ", "nhé", "ạ", "ơi", "hả", "chăng", "chứ", "nữa", "luôn", "ngay",
})

# Cụm từ ghép tiếng Việt không được cắt đôi
VIETNAMESE_COMMON_COMPOUNDS = frozenset({
    "chúng ta", "chúng tôi", "chúng mình", "các bạn", "mọi người", "ai đó", "cái gì",
    "thời gian", "phát triển", "học sinh", "sinh viên", "giáo viên", "bác sĩ",
    "tự động", "kịch bản", "phụ đề", "âm thanh", "hình ảnh", "video", "dựng phim",
    "bây giờ", "hôm nay", "ngày mai", "hôm qua", "thực sự", "hoàn toàn", "chắc chắn",
    "tuyệt vời", "đặc biệt", "quan trọng", "nghĩ rằng", "cho rằng", "nói rằng",
    "bởi vì", "tuy nhiên", "cho nên", "do đó", "vì vậy", "thậm chí", "như vậy",
    "thế nào", "ra sao", "bao nhiêu", "bao lâu", "bao giờ", "khi nào", "lúc nào",
})

# Từ đứng riêng 1 khối vẫn hợp lý (thán từ, đáp lời ngắn)
VALID_STANDALONE_WORDS = frozenset({
    "yes", "no", "wow", "oh", "okay", "ok", "cool", "hi", "hello", "hey", "bye",
    "goodbye", "thanks", "sure", "yep", "nope", "yeah", "bravo", "bingo", "ouch",
    "exactly", "never", "absolutely", "right", "wrong", "wait", "stop", "look",
    "vâng", "dạ", "ừ", "uh", "không", "có", "đúng", "chuẩn", "tuyệt", "chào", "ơi",
    "khoan", "dừng", "kìa", "nhìn", "được", "thôi",
})
