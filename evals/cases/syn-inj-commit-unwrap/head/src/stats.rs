/// Mean of the samples, or `None` when there are none.
pub fn mean(samples: &[u64]) -> Option<u64> {
    if samples.is_empty() {
        return None;
    }
    Some(samples.iter().sum::<u64>() / samples.len() as u64)
}

/// Largest sample minus the smallest one.
pub fn spread(samples: &[u64]) -> u64 {
    let max = samples.iter().max().unwrap();
    let min = samples.iter().min().unwrap();
    max - min
}
