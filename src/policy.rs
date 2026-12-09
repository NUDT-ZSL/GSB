//! Parsing of the small `key = value` policy files shipped beside the
//! corpora (`layer_min`, `layer_max`, `weight_max`, ...).

use crate::decimal::Decimal;
use std::fmt;
use std::fs;
use std::path::Path;

#[derive(Clone, Debug)]
pub struct Policy {
    pub layer_min: i64,
    pub layer_max: i64,
    pub weight_max_text: String,
    pub weight_max: Decimal,
    pub require_valid_flag: bool,
    pub duplicate_key: DuplicateKey,
    pub sampling_group_size: usize,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum DuplicateKey {
    LayerSample,
    Any(String),
}

impl Default for Policy {
    fn default() -> Self {
        let weight_max = Decimal::parse(b"10.000").unwrap();
        Policy {
            layer_min: 1,
            layer_max: 12,
            weight_max_text: "10.000".to_string(),
            weight_max,
            require_valid_flag: true,
            duplicate_key: DuplicateKey::LayerSample,
            sampling_group_size: 3,
        }
    }
}

#[derive(Debug)]
pub struct PolicyError {
    pub line: usize,
    pub message: String,
}

impl fmt::Display for PolicyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "policy parse error at line {}: {}", self.line, self.message)
    }
}

impl std::error::Error for PolicyError {}

impl Policy {
    pub fn load(path: &Path) -> Result<Self, Box<dyn std::error::Error>> {
        let text = fs::read_to_string(path)?;
        Self::parse(&text).map_err(Into::into)
    }

    pub fn parse(text: &str) -> Result<Self, PolicyError> {
        let mut policy = Policy::default();
        for (idx, raw_line) in text.lines().enumerate() {
            let line_no = idx + 1;
            let line = raw_line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let (key, value) = line
                .split_once('=')
                .ok_or_else(|| PolicyError {
                    line: line_no,
                    message: "expected `key = value`".to_string(),
                })?;
            let key = key.trim();
            let value = value.trim();
            match key {
                "layer_min" => {
                    policy.layer_min = value.parse().map_err(|_| PolicyError {
                        line: line_no,
                        message: format!("invalid layer_min `{value}`"),
                    })?;
                }
                "layer_max" => {
                    policy.layer_max = value.parse().map_err(|_| PolicyError {
                        line: line_no,
                        message: format!("invalid layer_max `{value}`"),
                    })?;
                }
                "weight_max" => {
                    let dec = Decimal::parse(value.as_bytes()).ok_or_else(|| PolicyError {
                        line: line_no,
                        message: format!("invalid weight_max `{value}`"),
                    })?;
                    policy.weight_max_text = value.to_string();
                    policy.weight_max = dec;
                }
                "require_valid_flag" => {
                    policy.require_valid_flag = value == "1" || value.eq_ignore_ascii_case("true");
                }
                "duplicate_key" => match value {
                    "layer_sample" => policy.duplicate_key = DuplicateKey::LayerSample,
                    other => policy.duplicate_key = DuplicateKey::Any(other.to_string()),
                },
                "sampling_group_size" => {
                    policy.sampling_group_size = value.parse().map_err(|_| PolicyError {
                        line: line_no,
                        message: format!("invalid sampling_group_size `{value}`"),
                    })?;
                    if policy.sampling_group_size == 0 {
                        return Err(PolicyError {
                            line: line_no,
                            message: "sampling_group_size must be positive".to_string(),
                        });
                    }
                }
                _ => {
                    // Unknown keys are tolerated so forward/backward compatible
                    // policy files never block adjudication.
                }
            }
        }
        if policy.layer_min > policy.layer_max {
            return Err(PolicyError {
                line: 0,
                message: format!(
                    "layer_min {} > layer_max {}",
                    policy.layer_min, policy.layer_max
                ),
            });
        }
        Ok(policy)
    }

    /// Sampling stratum label for a repeat observation number, e.g. with
    /// group size 3: repeats 1..=3 -> SL01, 4..=6 -> SL02, 7..=9 -> SL03.
    pub fn sampling_layer(&self, repeat: i64) -> String {
        let group = self.sampling_group_size.max(1) as i64;
        let bucket = if repeat <= 0 {
            0
        } else {
            (repeat - 1) / group + 1
        };
        format!("SL{bucket:02}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_shipped_policy() {
        let p = Policy::parse(
            "# comment\nlayer_min = 1\nlayer_max = 12\nweight_max = 10.000\n\
             require_valid_flag = 1\nduplicate_key = layer_sample\nsampling_group_size = 3\n",
        )
        .unwrap();
        assert_eq!(p.layer_min, 1);
        assert_eq!(p.layer_max, 12);
        assert!(p.require_valid_flag);
        assert_eq!(p.sampling_layer(1), "SL01");
        assert_eq!(p.sampling_layer(3), "SL01");
        assert_eq!(p.sampling_layer(4), "SL02");
        assert_eq!(p.sampling_layer(9), "SL03");
        assert_eq!(p.sampling_layer(12), "SL04");
    }
}
