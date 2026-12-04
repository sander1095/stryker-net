| Project | Scenario | Variant | n | Stryker wall (median) | Analysis | Initial build | Tests + mutation | Δ Stryker vs baseline | CI job (restore+prebuild+Stryker) | Obj assemblies rebuilt |
|---|---|---|---|---|---|---|---|---|---|---|
| App-vNext/Polly | prebuilt | baseline | 3 | 51.9 s | 3.8 s | 5.7 s | 41.5 s | — | 62.3 s | 3/3 |
| App-vNext/Polly | prebuilt | patched | 3 | 47.5 s | 4.0 s | 1.6 s | 41.3 s | -4.4 s (-8%) | 57.5 s | 0/3 |
| App-vNext/Polly | prebuilt | patched+no-build | 3 | 44.7 s | 4.0 s | 0.0 s | 41.0 s | -7.2 s (-14%) | 53.8 s | 0/3 |
| App-vNext/Polly | cold | baseline | 3 | 53.4 s | 3.4 s | 7.9 s | 41.8 s | — | 55.8 s | n/a |
| App-vNext/Polly | cold | patched | 3 | 53.6 s | 3.9 s | 7.9 s | 41.4 s | +0.2 s (+0%) | 56.1 s | n/a |
| Testably/Testably.Abstractions | prebuilt | baseline | 3 | 27.8 s | 6.7 s | 20.6 s | 0.0 s | — | 66.8 s | 3/3 |
| Testably/Testably.Abstractions | prebuilt | patched | 3 | 13.9 s | 7.7 s | 5.6 s | 0.0 s | -13.8 s (-51%) (setup only) | 51.1 s | 0/3 |
| Testably/Testably.Abstractions | prebuilt | patched+no-build | 3 | 8.1 s | 7.5 s | 0.0 s | 0.0 s | -19.7 s (-72%) (setup only) | 47.7 s | 0/3 |
| Testably/Testably.Abstractions | cold | baseline | 3 | 47.7 s | 6.2 s | 41.0 s | 0.0 s | — | 50.8 s | n/a |
| Testably/Testably.Abstractions | cold | patched | 3 | 48.6 s | 7.4 s | 40.8 s | 0.0 s | +0.9 s (+2%) (setup only) | 51.7 s | n/a |
| egil/Htmxor | prebuilt | baseline | 2 | 311.1 s | 6.2 s | 6.8 s | 297.6 s | — | 337.9 s | 2/2 |
| egil/Htmxor | prebuilt | patched | 2 | 338.8 s | 4.8 s | 5.8 s | 327.8 s | +27.7 s (+9%) | 366.8 s | 2/2 |
| egil/Htmxor | prebuilt | patched+no-build | 2 | 296.7 s | 4.6 s | 0.0 s | 291.7 s | -14.3 s (-5%) | 321.7 s | 0/2 |
