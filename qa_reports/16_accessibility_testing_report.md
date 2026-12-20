# Accessibility Testing Report (WCAG 2.2 AA)

## Measured Luminance Contrast
| Theme | Pair | Ratio | Normal Text (>=4.5:1) | UI (>=3:1) |
|---|---|---:|---|---|
| light | ink on canvas | **17.1:1** | PASS | PASS |
| light | ink on surface | **17.85:1** | PASS | PASS |
| light | muted on canvas | **6.0:1** | PASS | PASS |
| light | muted on surface | **6.27:1** | PASS | PASS |
| light | link on soft | **5.77:1** | PASS | PASS |
| light | link on surface | **6.39:1** | PASS | PASS |
| light | white on primary (#2563eb) | **5.17:1** | PASS | PASS |
| light | good on surface | **6.11:1** | PASS | PASS |
| light | danger on surface | **6.5:1** | PASS | PASS |
| dark | ink on canvas | **16.12:1** | PASS | PASS |
| dark | ink on surface | **15.0:1** | PASS | PASS |
| dark | muted on canvas | **9.35:1** | PASS | PASS |
| dark | muted on surface | **8.7:1** | PASS | PASS |
| dark | link on soft | **6.96:1** | PASS | PASS |
| dark | link on surface | **8.68:1** | PASS | PASS |
| dark | white on primary (#2563eb) | **5.17:1** | PASS | PASS |
| dark | good on surface | **9.67:1** | PASS | PASS |
| dark | danger on surface | **8.31:1** | PASS | PASS |
| dark | DARK BUG: ink (#eff4ff) on hardcoded pre bg-slate-100 (#f1f5f9) | **1.01:1** | FAIL | FAIL |
| dark | DARK BUG: hljs github keyword (#d73a49) on dark surface (#151f30) | **3.61:1** | FAIL | PASS |
| dark | DARK BUG: disabled btn text-link (#9bbcff) on bg-soft (#1b3050) | **6.96:1** | PASS | PASS |
| dark | amber-500 status dot on rail light | **2.05:1** | FAIL | FAIL |
| dark | amber-500 status dot on rail dark | **8.03:1** | PASS | PASS |

**Confirmed Defects:** BUG-012 (`1.01:1` dark-mode code block), BUG-032 (`2.05:1` light-mode amber-500 dot).
**Blocked/Not Run:** axe-core, interactive keyboard/focus-trap browser testing, VoiceOver/NVDA.
