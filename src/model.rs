//! Stable verdict / category vocabulary and JSON writing helpers.

use std::fmt::Write as _;
use std::io::{self, Write};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Accepted,
    Rejected,
}

impl Verdict {
    pub fn code(self) -> &'static str {
        match self {
            Verdict::Accepted => "accepted",
            Verdict::Rejected => "rejected",
        }
    }
}

/// Rejection categories.  The first four are the contract categories named
/// by the task; `InvalidFlag` is the policy-gated validity flag case (the
/// shipped `boundary.tsv` carries one deliberate `flag=0` row).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Category {
    CrossBlockIncomplete,
    DuplicateNumber,
    InvalidWeight,
    LayerOutOfRange,
    InvalidFlag,
}

impl Category {
    pub fn code(self) -> &'static str {
        match self {
            Category::CrossBlockIncomplete => "cross_block_incomplete",
            Category::DuplicateNumber => "duplicate_number",
            Category::InvalidWeight => "invalid_weight",
            Category::LayerOutOfRange => "layer_out_of_range",
            Category::InvalidFlag => "invalid_flag",
        }
    }

    pub fn zh(self) -> &'static str {
        match self {
            Category::CrossBlockIncomplete => "跨块残缺",
            Category::DuplicateNumber => "重复编号",
            Category::InvalidWeight => "权重非法",
            Category::LayerOutOfRange => "层号越界",
            Category::InvalidFlag => "有效标志非法",
        }
    }

    pub fn all() -> [Category; 5] {
        [
            Category::CrossBlockIncomplete,
            Category::DuplicateNumber,
            Category::InvalidWeight,
            Category::LayerOutOfRange,
            Category::InvalidFlag,
        ]
    }
}

/// One adjudicated record (or the final unterminated fragment).  All byte
/// offsets are absolute offsets in the original stream and are independent
/// of the chunking scheme used to feed the kernel.
#[derive(Debug, Clone)]
pub struct Decision {
    pub seq: u64,
    pub terminated: bool,
    pub verdict: Verdict,
    pub category: Option<Category>,
    /// First byte of the record content (after the previous LF).
    pub byte_start: u64,
    /// One past the last content byte; for a terminated record this is the
    /// offset of the terminating LF.
    pub byte_end: u64,
    pub newline_offset: Option<u64>,
    pub layer_text: String,
    pub layer: Option<i64>,
    pub sample: String,
    pub repeat: Option<i64>,
    pub weight_text: String,
    pub flag_text: String,
    pub sampling_layer: Option<String>,
    /// For duplicate rejections: the sequence / byte start of the first
    /// accepted record owning the same `(layer, sample)` key.
    pub owner_seq: Option<u64>,
    pub owner_byte_start: Option<u64>,
    /// Chunk indices whose bytes cover this record (in the driving plan).
    pub chunk_first: u64,
    pub chunk_last: u64,
}

impl Decision {
    pub fn is_accepted(&self) -> bool {
        self.verdict == Verdict::Accepted
    }

    /// Serialize as one JSON object followed by a newline.
    pub fn write_jsonl<W: Write>(&self, out: &mut W) -> io::Result<()> {
        let mut s = String::with_capacity(256);
        s.push('{');
        write!(s, "\"seq\":{},", self.seq).unwrap();
        write!(s, "\"terminated\":{},", self.terminated).unwrap();
        write!(s, "\"verdict\":\"{}\",", self.verdict.code()).unwrap();
        match self.category {
            Some(c) => {
                write!(s, "\"category\":\"{}\",", c.code()).unwrap();
                write!(s, "\"category_code\":\"{}\",", c.code()).unwrap();
                write_json_string(&mut s, "category_zh", c.zh());
                s.push(',');
            }
            None => {
                s.push_str("\"category\":null,\"category_code\":null,\"category_zh\":null,");
            }
        }
        write!(s, "\"byte_start\":{},", self.byte_start).unwrap();
        write!(s, "\"byte_end\":{},", self.byte_end).unwrap();
        match self.newline_offset {
            Some(v) => write!(s, "\"newline_offset\":{v},").unwrap(),
            None => s.push_str("\"newline_offset\":null,"),
        }
        write_json_string(&mut s, "layer_text", &self.layer_text);
        s.push(',');
        match self.layer {
            Some(v) => write!(s, "\"layer\":{v},").unwrap(),
            None => s.push_str("\"layer\":null,"),
        }
        write_json_string(&mut s, "sample", &self.sample);
        s.push(',');
        match self.repeat {
            Some(v) => write!(s, "\"repeat\":{v},").unwrap(),
            None => s.push_str("\"repeat\":null,"),
        }
        write_json_string(&mut s, "weight_text", &self.weight_text);
        s.push(',');
        write_json_string(&mut s, "flag_text", &self.flag_text);
        s.push(',');
        match &self.sampling_layer {
            Some(v) => write_json_string(&mut s, "sampling_layer", v),
            None => s.push_str("\"sampling_layer\":null"),
        }
        s.push(',');
        match self.owner_seq {
            Some(v) => write!(s, "\"first_owner_seq\":{v},").unwrap(),
            None => s.push_str("\"first_owner_seq\":null,"),
        }
        match self.owner_byte_start {
            Some(v) => write!(s, "\"first_owner_byte_start\":{v},").unwrap(),
            None => s.push_str("\"first_owner_byte_start\":null,"),
        }
        write!(s, "\"chunk_first\":{},", self.chunk_first).unwrap();
        write!(s, "\"chunk_last\":{}", self.chunk_last).unwrap();
        s.push('}');
        s.push('\n');
        out.write_all(s.as_bytes())
    }
}

/// Append `"key":"escaped value"` to `s` (no comma handling; callers manage
/// commas between fields).
pub fn write_json_string(s: &mut String, key: &str, value: &str) {
    s.push('"');
    s.push_str(key);
    s.push_str("\":\"");
    append_json_escaped(s, value);
    s.push('"');
}

/// Append a JSON-escaped string body.  Control bytes use `\u00XX` so the
/// `layer\x01sample` dedup key round-trips exactly; valid UTF-8 multibyte
/// characters are emitted raw.
pub fn append_json_escaped(s: &mut String, value: &str) {
    for ch in value.chars() {
        match ch {
            '"' => s.push_str("\\\""),
            '\\' => s.push_str("\\\\"),
            '\n' => s.push_str("\\n"),
            '\r' => s.push_str("\\r"),
            '\t' => s.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                write!(s, "\\u{:04x}", c as u32).unwrap();
            }
            c => s.push(c),
        }
    }
}

/// Escape raw bytes as a JSON string body.  Valid UTF-8 sequences are kept
/// raw; invalid bytes are emitted as `\uFFFD`-free `\u00XX` escapes.
pub fn append_json_escaped_bytes(s: &mut String, bytes: &[u8]) {
    let mut i = 0;
    while i < bytes.len() {
        let b = bytes[i];
        if b == b'"' {
            s.push_str("\\\"");
            i += 1;
        } else if b == b'\\' {
            s.push_str("\\\\");
            i += 1;
        } else if b == b'\n' {
            s.push_str("\\n");
            i += 1;
        } else if b == b'\r' {
            s.push_str("\\r");
            i += 1;
        } else if b == b'\t' {
            s.push_str("\\t");
            i += 1;
        } else if b < 0x20 {
            write!(s, "\\u{:04x}", b).unwrap();
            i += 1;
        } else if b < 0x80 {
            s.push(b as char);
            i += 1;
        } else {
            // Decode one UTF-8 sequence; corpora are valid UTF-8, but keep
            // the writer total for arbitrary byte streams.
            let len = if b >= 0xF0 {
                4
            } else if b >= 0xE0 {
                3
            } else {
                2
            };
            if i + len <= bytes.len() && std::str::from_utf8(&bytes[i..i + len]).is_ok() {
                s.push_str(std::str::from_utf8(&bytes[i..i + len]).unwrap());
                i += len;
            } else {
                write!(s, "\\u{:04x}", b).unwrap();
                i += 1;
            }
        }
    }
}
