# Risk Assessment Matrix

| Risk | Likelihood | Impact | Rating | Mitigating Action |
|---|---|---|---|---|
| Live site completely non-functional (BUG-001) | Certain (Active) | Critical | **EXTREME** | Deploy backend, set env vars & CORS |
| Public exposure of PDFs & Gemini quota (BUG-002) | High | Critical | **EXTREME** | Add auth, tenant isolation, rate limits |
| Silent file overwrite / data loss (BUG-005) | Medium | High | **HIGH** | Check hash & collision before write |
| Indirect prompt injection (BUG-010/006) | High | High | **HIGH** | Fence context + enforce threshold |
| Single global lock DoS / timeout (BUG-011) | High | High | **HIGH** | Release lock around Gemini HTTP calls |
| Dark-mode unreadable code blocks (BUG-012) | Certain | Medium | **HIGH** | Fix theme CSS token & hljs stylesheet |
| Unscanned CVEs in deps (pip-audit/npm/trivy blocked) | Unknown | High | **HIGH** | Run SCA in CI before release |
| Unverified live LLM hallucination/cost | Unknown | High | **HIGH** | Approve live RAGAS/DeepEval run |
