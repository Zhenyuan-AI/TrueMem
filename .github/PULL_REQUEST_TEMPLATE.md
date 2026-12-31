## Summary
<!-- Concise explanation of what changed and why. -->

## Verification Checklist
- [ ] `python3 scripts/check_v7_boundaries.py` passes
- [ ] `python3 -u -X utf8 -m unittest tests/test_commercial_hygiene.py` passes
- [ ] `python3 -u -X utf8 -m unittest discover -s tests` passes
- [ ] If `apps/web/` changed: `npm run build` passes with zero bare hex colors or bare Unicode icon glyphs
- [ ] Zero plaintext secrets, personal names, or tenant hardcoding introduced
