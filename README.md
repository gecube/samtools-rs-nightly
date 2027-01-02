# samtools-rs nightly

Speed of [samtools-rs](https://github.com/gecube/samtools-rs), measured every night on GitHub's free runners, many
times over. Every pull request there is measured against its base before it is merged (its AGENTS.md); these nightly
runs add what one Mac cannot give: hundreds of runs on several kinds of machine, and a record of main over time.

## What runs, and when

`.github/workflows/nightly.yml`, every night from 22:00 UTC:

| Platform | Runner | Shards | Workload |
|---|---|---|---|
| Linux arm64 (Neoverse; the NEON code, like the Apple chips the port is for) | `ubuntu-24.04-arm`, 4 CPUs, 16 GB | 8 | `minibwa map` on GRCh38 and on T2T-CHM13 (4 shards each), 1M pairs of real reads |
| Linux x64 | `ubuntu-latest`, 4 CPUs, 16 GB | 4 | the samtools and bcftools commands of hts-conformance's `spec/perf.tsv` on its 1M-read corpus (55 rows) |
| macOS arm64 | `macos-latest`, 3 CPUs, 7 GB | 3 | the same commands (2 shards); `minibwa map` on a 150 Mb synthetic genome (1 shard) |

What is compared:

- **main** against the main measured the night before (`results/last-main.txt`). When main has not moved, base and
  head are the same commit: an A/A comparison, whose result is the noise.
- **every open PR**: its head against its merge base with main.

Each commit is built once per platform (and kept in the cache). Then each shard runs rounds until its time is up
(300 minutes at night): in every round each comparison's base and head run one after the other on the same input,
the order swapped every other round, so that the machine's own speed and load fall on both. minibwa's first run of
each binary is a warm-up and is not counted; the SAM it writes, minus its @PG lines, must hash the same in every run
of a comparison. The samples (wall time, CPU time, peak RSS, and cycles and instructions where the runner counts
them, with the machine's description) are kept as the run's artifacts for 90 days.

## How a result is read

For each round the head's time is divided by the base's next to it. Across a platform's shards these ratios give the
median change and a 95% interval (a two-level bootstrap: shards, then rounds within them). The primary metric is
cycles where the runner counts them, else wall time. On the first runs `perf stat` counted cycles and instructions on
the Linux arm64 runners (Neoverse N2 and V3) but not on the x64 ones (AMD EPYC: "cycles not supported"), so x64 is
judged on wall time; instructions are shown too: between runs of the same binary they moved by 0.01%.

- **slower**: the interval's lower end is above +1% (minibwa) or +2% (a samtools row);
- **faster**: its upper end is below -1% (or -2%);
- **more memory**: the median peak RSS is up by more than 5%;
- **SAM differs** (minibwa) or **exit status** (a command's exit status differs between base and head, or is not 0):
  raised whatever the times say;
- a samtools row whose base takes under 0.25 s gets no verdict (start-up and timer resolution decide it), and neither
  does anything with under 6 paired rounds (a short run by hand: an A/A of 3 rounds came out at +1.2% [+0.4, +1.7]).

A slower verdict, a differing SAM or exit status opens (or adds to) an issue labelled `regression` naming the PR or
main and the numbers. Each night's results go into `results/<date>/<run>.json`, one line per comparison and workload
into `results/history.jsonl`, and the tables below.

## Running it by hand

Actions › Nightly › Run workflow: a base and a head (any ref or commit of samtools-rs) compare those two; left empty,
the nightly comparisons (and the open PRs with "prs"). The shard counts and minutes default to a small run (2 arm64
shards of 15 minutes). "force_alarm" opens and closes a test issue, to check that path.

## Inputs

The release [`data-v1`](https://github.com/gecube/samtools-rs-nightly/releases/tag/data-v1), made once by
`.github/workflows/data.yml`:

- **minibwa indexes** of GRCh38 (`GCA_000001405.15_GRCh38_no_alt_analysis_set.fna`) and T2T-CHM13 (`chm13v2.0.fa`),
  from GenACGT's [Zenodo record 24241986](https://zenodo.org/records/24241986) (CC BY 4.0), checked against their
  SHA-256 there (`a1b67af5…63cc` and `c48245bc…15ea`), unpacked from xz and packed again with zstd in parts under
  2 GiB (`grch38.sha256`, `chm13.sha256` list the parts' hashes).
- **reads**: the first 1,000,000 pairs of HG002 (GIAB's Ashkenazi son), NovaSeq 2×150 PCR-free, from Google's public
  genomics data:
  `https://storage.googleapis.com/brain-genomics-public/research/sequencing/fastq/novaseq/wgs_pcr_free/30x/HG002.novaseq.pcr-free.30x.{R1,R2}.fastq.gz`
  (`hg002.1m.sha256` has the subsets' hashes).
- the samtools workload and the small genome come from [hts-conformance](https://github.com/gecube/hts-conformance)
  at the commit samtools-rs main pins (`CONFORMANCE`): its corpus is made on the runner by its own oracle action.

## Limits

These are shared virtual machines: their speed changes from one to the next and within a night. The pairing and the
many rounds take most of that out, and the A/A comparisons show what is left. Linux arm64 is not macOS: a change can
behave differently on an Apple chip, so a PR's own measurement on a Mac still counts first.

## Latest run

<!-- latest:begin -->
Run of 2027-01-02 ([log](https://github.com/gecube/samtools-rs-nightly/actions/runs/53235895735)). Change = head against base, median of the per-round ratios, with its 95% interval; the primary metric is cycles where the runner counts them, else wall time.

| Comparison | Platform | Workload | Shards × rounds | Base wall | Change (primary) | CPU | Instructions | Peak RSS | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| main 1d8e1e4 → f22cabb | darwin-arm64 | minibwa-small | 1 × 80 | 12.5 s | wall -0.5% [-2.5, +1.4] | -0.8% [-2.0, +0.6] | – | -0.0% | same |
| main 1d8e1e4 → f22cabb | linux-aarch64 | minibwa-chm13 | 4 × 37 | 38.6 s | cycles +0.0% [-0.1, +0.4] | +0.0% [-0.1, +0.4] | -0.1% | +0.0% | same |
| main 1d8e1e4 → f22cabb | linux-aarch64 | minibwa-grch38 | 4 × 34 | 41.9 s | cycles +0.0% [-0.1, +0.2] | -0.0% [-0.1, +0.3] | -0.1% | -0.0% | same |
| PR #34 1d8e1e4 → 7bcf54f | darwin-arm64 | minibwa-small | 1 × 80 | 12.5 s | wall +1.2% [-0.1, +2.6] | +0.8% [-0.3, +2.1] | – | -0.0% | same |
| PR #34 1d8e1e4 → 7bcf54f | linux-aarch64 | minibwa-chm13 | 4 × 37 | 38.6 s | cycles +0.0% [-0.2, +0.2] | +0.0% [-0.2, +0.2] | +0.0% | +0.0% | same |
| PR #34 1d8e1e4 → 7bcf54f | linux-aarch64 | minibwa-grch38 | 4 × 34 | 41.9 s | cycles -0.0% [-0.2, +0.1] | +0.0% [-0.2, +0.1] | -0.0% | +0.0% | same |
| PR #35 5a5e797 → 6bbb5da | darwin-arm64 | minibwa-small | 1 × 80 | 12.5 s | wall -0.5% [-2.5, +1.6] | -0.6% [-2.7, +1.1] | – | -0.0% | same |
| PR #35 5a5e797 → 6bbb5da | linux-aarch64 | minibwa-chm13 | 4 × 37 | 38.8 s | cycles -0.0% [-0.3, +0.5] | -0.0% [-0.2, +0.5] | -0.0% | +0.0% | same |
| PR #35 5a5e797 → 6bbb5da | linux-aarch64 | minibwa-grch38 | 4 × 34 | 41.8 s | cycles +0.1% [-0.0, +0.2] | +0.1% [-0.0, +0.2] | +0.0% | +0.0% | same |
| PR #36 5a5e797 → af06b68 | darwin-arm64 | minibwa-small | 1 × 80 | 12.5 s | wall -0.3% [-1.9, +2.4] | -0.4% [-1.8, +1.0] | – | -0.1% | same |
| PR #36 5a5e797 → af06b68 | linux-aarch64 | minibwa-chm13 | 4 × 37 | 38.8 s | cycles +0.0% [-0.2, +0.1] | +0.0% [-0.1, +0.2] | +0.0% | -0.0% | same |
| PR #36 5a5e797 → af06b68 | linux-aarch64 | minibwa-grch38 | 4 × 34 | 42.0 s | cycles -0.0% [-0.2, +0.2] | -0.0% [-0.2, +0.1] | -0.0% | -0.0% | same |
| PR #38 5a5e797 → 0e997a7 | darwin-arm64 | minibwa-small | 1 × 80 | 12.5 s | wall -0.2% [-1.9, +1.8] | -0.7% [-2.4, +0.7] | – | +0.0% | same |
| PR #38 5a5e797 → 0e997a7 | linux-aarch64 | minibwa-chm13 | 4 × 37 | 38.5 s | cycles +0.0% [-0.1, +0.3] | +0.0% [-0.1, +0.3] | +0.0% | +0.0% | same |
| PR #38 5a5e797 → 0e997a7 | linux-aarch64 | minibwa-grch38 | 4 × 34 | 41.9 s | cycles -0.0% [-0.2, +0.1] | -0.1% [-0.2, +0.1] | -0.0% | -0.0% | same |
| PR #46 5a5e797 → fa03477 | darwin-arm64 | minibwa-small | 1 × 80 | 12.6 s | wall -0.4% [-1.8, +2.1] | -0.9% [-2.3, +1.9] | – | +0.0% | same |
| PR #46 5a5e797 → fa03477 | linux-aarch64 | minibwa-chm13 | 4 × 37 | 38.8 s | cycles -0.1% [-0.2, +0.4] | -0.1% [-0.1, +0.4] | +0.0% | -0.0% | same |
| PR #46 5a5e797 → fa03477 | linux-aarch64 | minibwa-grch38 | 4 × 34 | 41.8 s | cycles -0.0% [-0.2, +0.3] | +0.0% [-0.2, +0.3] | +0.0% | -0.0% | same |
| main 1d8e1e4 → f22cabb | darwin-arm64 | samtools, 55 rows | 2 × 10 | | wall, geometric mean of the rows -0.1% | | | | faster: markdup_optical/1, markdup_optical/4; collate/1: more memory; collate_fast/4: more memory; fixmate/4: more memory |
| main 1d8e1e4 → f22cabb | linux-x86_64 | samtools, 55 rows | 4 × 12 | | wall, geometric mean of the rows -1.0% | | | | faster: markdup_optical/1, markdup_optical/4 |
| PR #34 1d8e1e4 → 7bcf54f | darwin-arm64 | samtools, 55 rows | 2 × 10 | | wall, geometric mean of the rows +0.1% | | | | faster: merge/4 |
| PR #34 1d8e1e4 → 7bcf54f | linux-x86_64 | samtools, 55 rows | 4 × 12 | | wall, geometric mean of the rows -0.0% | | | | same |
| PR #35 5a5e797 → 6bbb5da | darwin-arm64 | samtools, 55 rows | 2 × 10 | | wall, geometric mean of the rows +2.4% | | | | slower: import/1, import/4, markdup_optical/1, sort_m50/1 |
| PR #35 5a5e797 → 6bbb5da | linux-x86_64 | samtools, 55 rows | 4 × 12 | | wall, geometric mean of the rows +0.2% | | | | same |
| PR #36 5a5e797 → af06b68 | darwin-arm64 | samtools, 55 rows | 2 × 10 | | wall, geometric mean of the rows +0.1% | | | | same |
| PR #36 5a5e797 → af06b68 | linux-x86_64 | samtools, 55 rows | 4 × 12 | | wall, geometric mean of the rows +0.0% | | | | same |
| PR #38 5a5e797 → 0e997a7 | darwin-arm64 | samtools, 55 rows | 2 × 10 | | wall, geometric mean of the rows +0.2% | | | | faidx/-: more memory |
| PR #38 5a5e797 → 0e997a7 | linux-x86_64 | samtools, 55 rows | 4 × 12 | | wall, geometric mean of the rows +0.1% | | | | same |
| PR #46 5a5e797 → fa03477 | darwin-arm64 | samtools, 55 rows | 2 × 10 | | wall, geometric mean of the rows -1.4% | | | | faster: view_sam/1, view_sam/4, view_sam/8; faidx/-: more memory |
| PR #46 5a5e797 → fa03477 | linux-x86_64 | samtools, 55 rows | 4 × 12 | | wall, geometric mean of the rows -1.8% | | | | faster: view_sam/1, view_sam/4, view_sam/8 |
<!-- latest:end -->

## main over time

<!-- trend:begin -->
main, night by night: minibwa's median wall time of the night's head (and its change against the night before), samtools' geometric mean change of the rows.

| Night | main | minibwa-chm13 (linux-aarch64) | minibwa-grch38 (linux-aarch64) | minibwa-small (darwin-arm64) | samtools (darwin-arm64) | samtools (linux-x86_64) |
|---|---|---|---|---|---|---|
| 2027-01-02 | f22cabb | 38.8 s (+0.0% [-0.1, +0.4]) | 42.0 s (+0.0% [-0.1, +0.2]) | 12.4 s (-0.5% [-2.5, +1.4]) | -0.1% | -1.0% |
| 2027-01-01 | 1d8e1e4 | 38.3 s (+0.2% [+0.0, +0.3]) | 39.6 s (+0.3% [+0.1, +0.4]) | 12.3 s (-1.2% [-1.7, -0.5]) | +0.0% | -0.1% |
| 2026-12-31 | 8423fa9 | 32.7 s (+0.0% [-0.0, +0.1]) | 41.6 s (+0.0% [-0.1, +0.1]) | 12.2 s (-0.6% [-1.3, +0.2]) | +0.0% | -0.0% |
| 2026-12-30 | 8423fa9 | 36.6 s (-0.0% [-0.0, +0.0]) | 43.0 s (+0.0% [-0.1, +0.1]) | 12.7 s (-0.2% [-0.8, +0.7]) | +0.0% | +0.0% |
| 2026-12-29 | 8423fa9 | 37.6 s (-0.0% [-0.1, +0.1]) | 41.2 s (-0.0% [-0.1, +0.0]) |  |  | +0.0% |
| 2026-12-28 | 8423fa9 | 38.8 s (-0.0% [-0.1, +0.1]) | 40.6 s (-0.0% [-0.1, +0.1]) |  | +0.0% | -0.0% |
| 2026-12-27 | 8423fa9 | 31.3 s (+0.0% [-0.0, +0.1]) | 40.7 s (-0.0% [-0.1, +0.0]) |  | +0.1% | -0.0% |
| 2026-12-26 | 8423fa9 | 38.5 s (+0.0% [-0.1, +0.1]) | 41.2 s (-0.0% [-0.1, +0.0]) |  |  | +0.0% |
| 2026-12-25 | 8423fa9 | 38.6 s (-0.0% [-0.1, +0.1]) | 42.0 s (-0.0% [-0.1, +0.1]) | 12.5 s (-0.3% [-0.9, +0.4]) | -0.1% | -0.0% |
| 2026-12-24 | 8423fa9 | 33.0 s (-0.1% [-0.4, -0.0]) | 39.1 s (-0.3% [-0.4, -0.1]) |  |  | -0.0% |
| 2026-12-23 | 2bcb329 | 33.8 s (+0.0% [-0.1, +0.2]) | 41.1 s (+0.1% [-0.1, +0.3]) |  | -0.1% | +0.0% |
| 2026-12-22 | 4b504f6 | 38.4 s (+0.4% [+0.4, +0.6]) | 41.3 s (+0.4% [+0.3, +0.6]) |  | +0.1% | -0.2% |
| 2026-12-21 | 5b1788d | 39.4 s (-0.0% [-0.1, +0.1]) | 41.0 s (-0.1% [-0.2, +0.0]) | 12.4 s (-0.5% [-1.4, +0.3]) | -0.3% | +0.1% |
| 2026-12-20 | 7736653 | 38.3 s (+0.0% [-0.1, +0.2]) | 40.0 s (+0.0% [-0.0, +0.0]) | 11.7 s (-0.2% [-0.6, +0.5]) | +0.1% | +0.0% |
<!-- trend:end -->
