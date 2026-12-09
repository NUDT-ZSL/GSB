//! Exact decimal parsing and comparison for extraction weights.
//!
//! Weights arrive as ASCII text such as `5.015`, `100`, `0.001` or the
//! injected malformed tokens `bad-weight` / `1.2.3`.  Comparing parsed
//! floating point values would make boundary decisions depend on rounding,
//! so everything is kept as a signed mantissa plus a decimal scale.

use std::cmp::Ordering;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Decimal {
    pub negative: bool,
    pub mantissa: u128,
    pub scale: u32,
}

impl Decimal {
    /// Parse the strict decimal grammar `[+-]? digits ['.' digits]?`.
    /// Returns `None` for empty strings, multiple dots, non-digits or an
    /// exponent form (the field grammar of the profile never uses exponents).
    pub fn parse(bytes: &[u8]) -> Option<Decimal> {
        if bytes.is_empty() {
            return None;
        }
        let (negative, rest) = match bytes[0] {
            b'+' => (false, &bytes[1..]),
            b'-' => (true, &bytes[1..]),
            _ => (false, bytes),
        };
        if rest.is_empty() {
            return None;
        }
        let mut dot = None;
        let mut digits: u128 = 0;
        let mut digit_count = 0u32;
        for (i, &b) in rest.iter().enumerate() {
            match b {
                b'0'..=b'9' => {
                    digits = digits
                        .checked_mul(10)?
                        .checked_add(u128::from(b - b'0'))?;
                    digit_count += 1;
                }
                b'.' if dot.is_none() => dot = Some(i),
                _ => return None,
            }
        }
        if digit_count == 0 {
            return None;
        }
        let scale = match dot {
            Some(pos) => (rest.len() - pos - 1) as u32,
            None => 0,
        };
        Some(Decimal {
            negative,
            mantissa: digits,
            scale,
        })
    }

    /// Compare `self` with `other` as exact rational decimals.
    pub fn cmp_decimal(&self, other: &Decimal) -> Ordering {
        let (a_mant, a_scale, b_mant, b_scale) = align(self, other);
        let a_sign = if self.negative && a_mant != 0 { -1i128 } else { 1 };
        let b_sign = if other.negative && b_mant != 0 { -1i128 } else { 1 };
        let a = a_sign as i128 * a_mant as i128;
        let b = b_sign as i128 * b_mant as i128;
        let _ = a_scale;
        let _ = b_scale;
        a.cmp(&b)
    }

    pub fn is_positive(&self) -> bool {
        self.mantissa != 0 && !self.negative
    }
}

fn align(a: &Decimal, b: &Decimal) -> (u128, u32, u128, u32) {
    match a.scale.cmp(&b.scale) {
        Ordering::Less => {
            let factor = 10u128.pow(b.scale - a.scale);
            (a.mantissa * factor, b.scale, b.mantissa, b.scale)
        }
        Ordering::Greater => {
            let factor = 10u128.pow(a.scale - b.scale);
            (a.mantissa, a.scale, b.mantissa * factor, a.scale)
        }
        Ordering::Equal => (a.mantissa, a.scale, b.mantissa, b.scale),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_weight_boundaries() {
        let max = Decimal::parse(b"10.000").unwrap();
        assert_eq!(Decimal::parse(b"10.000").unwrap().cmp_decimal(&max), Ordering::Equal);
        assert!(Decimal::parse(b"10.001").unwrap().cmp_decimal(&max) == Ordering::Greater);
        assert!(Decimal::parse(b"9.999").unwrap().cmp_decimal(&max) == Ordering::Less);
        assert!(Decimal::parse(b"0").unwrap().is_positive() == false);
        assert!(Decimal::parse(b"-1.25").unwrap().is_positive() == false);
        assert!(Decimal::parse(b"0.001").unwrap().is_positive());
        assert!(Decimal::parse(b"bad-weight").is_none());
        assert!(Decimal::parse(b"1.2.3").is_none());
    }
}
