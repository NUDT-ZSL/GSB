//! # gsb-ledger
//!
//! Split-invariant adjudication kernel for geotechnical profile entry
//! streams.  The core [`Ledger`] accepts arbitrary byte chunks and produces
//! the same per-record decisions and cumulative account as a one-pass
//! whole-file computation, regardless of where chunks are cut.
//!
//! Typical streaming use:
//!
//! ```no_run
//! use gsb_ledger::{Ledger, Policy};
//!
//! let policy = Policy::parse("layer_min = 1\nlayer_max = 12\nweight_max = 10.000\n\
//!                             require_valid_flag = 1\nsampling_group_size = 3\n")
//!     .unwrap();
//! let mut ledger = Ledger::new(policy);
//! let decisions = ledger.feed(b"3\tZK03-\xe9\x92\xbb\xe5\xad\x94-00007-\xe5\x9c\x9f\xe6\xa0\xb7\t1\t0.800\t1\t0.1\n", 0);
//! let tail = ledger.finish();
//! assert_eq!(decisions.len() + tail.len(), 1);
//! assert_eq!(ledger.accepted_count(), 1);
//! ```

pub mod decimal;
pub mod drive;
pub mod keytable;
pub mod ledger;
pub mod model;
pub mod policy;
pub mod report;

pub use ledger::{parse_i64_ascii, Ledger};
pub use model::{Category, Decision, Verdict};
pub use policy::{DuplicateKey, Policy, PolicyError};
pub use drive::{read_cuts, BlockTiming, ChunkRange, Scheme};
