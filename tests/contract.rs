//! Library-level contract tests: arbitrary chunking must not change the
//! verdicts, byte intervals or cumulative account.

use gsb_ledger::{Category, Ledger, Policy};
use std::path::PathBuf;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn boundary_policy() -> Policy {
    Policy::load(&root().join("artifacts/verification/boundary/policy.conf")).unwrap()
}

fn run_with_chunks(data: &[u8], chunk_sizes: &[usize]) -> (Vec<gsb_ledger::Decision>, Ledger) {
    let mut ledger = Ledger::new(boundary_policy());
    let mut decisions = Vec::new();
    let mut offset = 0usize;
    let mut chunk_index = 0u64;
    if chunk_sizes.is_empty() {
        decisions.extend(ledger.feed(data, 0));
    } else {
        let mut size_iter = chunk_sizes.iter().cycle();
        while offset < data.len() {
            let size: usize = (*size_iter.next().unwrap()).max(1);
            let end = (offset + size).min(data.len());
            decisions.extend(ledger.feed(&data[offset..end], chunk_index));
            chunk_index += 1;
            offset = end;
        }
    }
    decisions.extend(ledger.finish());
    (decisions, ledger)
}

fn signature(decisions: &[gsb_ledger::Decision]) -> Vec<(u64, String, Option<String>, u64, u64, Option<u64>)> {
    decisions
        .iter()
        .map(|d| {
            (
                d.seq,
                d.verdict.code().to_string(),
                d.category.map(|c| c.code().to_string()),
                d.byte_start,
                d.byte_end,
                d.owner_seq,
            )
        })
        .collect()
}

#[test]
fn boundary_fixture_is_split_invariant_under_many_plans() {
    let data = std::fs::read(root().join("artifacts/verification/boundary/boundary.tsv")).unwrap();
    let (whole_dec, whole_ledger) = run_with_chunks(&data, &[]);
    let expected_categories: Vec<Option<Category>> = whole_dec.iter().map(|d| d.category).collect();
    assert_eq!(
        expected_categories,
        vec![
            None,
            Some(Category::DuplicateNumber),
            Some(Category::LayerOutOfRange),
            Some(Category::LayerOutOfRange),
            Some(Category::InvalidWeight),
            Some(Category::InvalidWeight),
            Some(Category::InvalidWeight),
            None,
            Some(Category::InvalidFlag),
        ]
    );
    assert_eq!(whole_ledger.accepted_count(), 2);
    assert_eq!(whole_ledger.rejected_count(), 7);

    let plans: Vec<Vec<usize>> = vec![
        vec![1],
        vec![2],
        vec![3, 7, 13],
        vec![16, 32, 64],
        vec![475],
        vec![1, 2, 3, 5, 8, 13, 21, 34],
        vec![101],
    ];
    for plan in plans {
        let (dec, ledger) = run_with_chunks(&data, &plan);
        assert_eq!(signature(&dec), signature(&whole_dec), "plan {plan:?} decisions");
        assert_eq!(ledger.accepted_count(), whole_ledger.accepted_count(), "plan {plan:?} accepted");
        assert_eq!(ledger.rejected_count(), whole_ledger.rejected_count(), "plan {plan:?} rejected");
        assert_eq!(
            ledger.rejected_by_category(),
            whole_ledger.rejected_by_category(),
            "plan {plan:?} categories"
        );
        assert_eq!(
            ledger.accepted_by_sampling_layer(),
            whole_ledger.accepted_by_sampling_layer(),
            "plan {plan:?} sampling"
        );
    }
}

#[test]
fn every_byte_cut_of_each_boundary_file_is_stable() {
    for file in ["single.tsv", "layer_boundary.tsv", "all_duplicates.tsv"] {
        let data = std::fs::read(root().join("artifacts/verification/boundary").join(file)).unwrap();
        let (base_dec, base_ledger) = run_with_chunks(&data, &[]);
        for cut in 0..=data.len() {
            let mut ledger = Ledger::new(boundary_policy());
            let mut dec = Vec::new();
            if cut > 0 {
                dec.extend(ledger.feed(&data[..cut], 0));
            }
            if cut < data.len() {
                dec.extend(ledger.feed(&data[cut..], 1));
            }
            dec.extend(ledger.finish());
            assert_eq!(signature(&dec), signature(&base_dec), "{file} cut={cut}");
            assert_eq!(ledger.accepted_count(), base_ledger.accepted_count(), "{file} cut={cut}");
        }
        // all_duplicates: exactly the first key owner accepted.
        if file == "all_duplicates.tsv" {
            assert_eq!(base_ledger.accepted_count(), 1);
            assert_eq!(*base_ledger.rejected_by_category().get("duplicate_number").unwrap(), 23);
        }
    }
}

#[test]
fn empty_and_zero_inputs_produce_empty_account() {
    for file in ["empty.tsv", "zero_entries.tsv"] {
        let path = root().join("artifacts/verification/boundary").join(file);
        if !path.exists() {
            continue;
        }
        let data = std::fs::read(&path).unwrap();
        let (dec, ledger) = run_with_chunks(&data, &[1, 4]);
        assert!(dec.is_empty(), "{file}");
        assert_eq!(ledger.accepted_count(), 0);
        assert_eq!(ledger.rejected_count(), 0);
        assert_eq!(ledger.bytes_seen(), 0);
    }
}

#[test]
fn prefix_snapshot_counts_match_prefix_processing() {
    let data = std::fs::read(root().join("artifacts/verification/truncated/truncated.tsv")).unwrap();
    // Feed the first 4096 bytes as a stream and read cumulative counters;
    // processing exactly that prefix through a fresh ledger must agree on
    // complete-record counts (the pending tail is not adjudicated mid-stream).
    let prefix = &data[..4096.min(data.len())];
    let mut streaming = Ledger::new(boundary_policy());
    streaming.feed(prefix, 0);
    let snap_accepted = streaming.accepted_count();
    let snap_rejected = streaming.rejected_count();
    let snap_complete = streaming.complete_records();

    let mut prefix_ledger = Ledger::new(boundary_policy());
    let mut decisions = prefix_ledger.feed(prefix, 0);
    // Do NOT call finish(): an ongoing stream has no final tail verdict.
    let _ = &mut decisions;
    assert_eq!(prefix_ledger.accepted_count(), snap_accepted);
    assert_eq!(prefix_ledger.rejected_count(), snap_rejected);
    assert_eq!(prefix_ledger.complete_records(), snap_complete);

    // Ending the same prefix emits exactly one cross-block tail decision when
    // the prefix is not newline terminated.
    let tail = prefix_ledger.finish();
    if prefix.last() != Some(&b'\n') {
        assert_eq!(tail.len(), 1);
        assert_eq!(tail[0].category, Some(Category::CrossBlockIncomplete));
        let expected_start = prefix
            .iter()
            .rposition(|&b| b == b'\n')
            .map(|pos| (pos + 1) as u64)
            .unwrap_or(0);
        assert_eq!(tail[0].byte_start, expected_start);
        assert_eq!(tail[0].byte_end, prefix.len() as u64);
    }
}
