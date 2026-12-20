# Workload assumptions

All workload versions currently equal `1`; parameter defaults and numerical limits are listed by `icd workloads`. Outputs use actual algorithms, not simulation substitutes.

| ID | Algorithm and output | Reference / assumptions |
| --- | --- | --- |
| primes | Sieve of Eratosthenes, inclusive integer limit | limit 10 gives 2, 3, 5, 7; limit ≤ 1,000,000 |
| matrix | Two seeded uniform NumPy arrays or explicit a/b input artifacts, matrix product | size ≤ 256; float64; output includes values, shape and sum |
| integration | Composite trapezoidal rule for x² on [0,1] | analytical integral 1/3; discretization error ≈ 1/(6n²) |
| monte_carlo | Seeded unit-square samples inside unit quarter circle | π estimate; statistical error decreases approximately as 1/√n; no fixed error guarantee |
| statistics | NumPy mean, population variance, min/max | 1–4,096 finite numeric inputs; variance uses ddof=0 |
| cpu | Sum of i² for i in range(iterations) | exact Python integer; reference n(n−1)(2n−1)/6 |
| memory | Allocate int64 arange and sum it | ≤ 8,000,000 elements, bounded to avoid sum overflow |
| file_processing | Write generated `ICD\n` records to a temporary file and SHA-256 readback | no user file paths; ≤ 1,000,000 lines |

Seeds make repeated stochastic runs deterministic within the tested NumPy environment. Bitwise reproducibility across dependency versions, BLAS implementations or hardware is not promised. Integration accumulates finite chunks using fsum; native array calls can delay cooperative cancellation until return. Temporary data and result bounds are independent of advisory memory reservations.

Trusted extensions: install examples/trusted_plugin as a separate distribution, then explicitly enable example.sum in workspace settings. Factories load through icd.workloads entry points in parent and process worker; no arbitrary source-file loading is supported.
