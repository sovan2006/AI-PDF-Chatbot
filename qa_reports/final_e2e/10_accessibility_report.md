# Accessibility Report (WCAG 2.2 AA)

- **Automated color-contrast verification (`qa_reports/remediation/wcag_after.json`):** **16/16 PASS** across light and dark modes (palette unchanged in this phase).
  - Dark-mode code block contrast: `1.01:1` (baseline FAIL) → **`15.19:1` (PASS)**.
  - Light-mode amber status dot contrast: `2.05:1` (baseline FAIL) → **`4.80:1` (PASS)**.
- **Code-level A11y controls confirmed:** `:focus-visible` outline, `prefers-reduced-motion`, `aria-label`/`aria-expanded`/`aria-controls` on nav & source drawers, modal Escape/focus return, `role="alert"` on inline Unlock error, `role="status"` on toasts and progress.
- **axe-core / screen-reader runtime audit:** **BLOCKED** (Playwright & `chrome_devtools` MCP unavailable in session).
