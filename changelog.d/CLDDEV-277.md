#### Fixed - crew: links between guides work in downloaded copies, and the configuration reference fits the page (CLDDEV-277)

- **Summary.** Links from one crew guide to another now open on GitHub from a downloaded DOCX or PDF, and the configuration reference's tables no longer run off the page.
- `docs/guides/crew/src/build.py` rewrites relative links in every guide, not only the Configuration Guide. 24 links in five guides pointed at a `.md` file that a download does not have.
- The configuration reference's key tables go from six columns to three: the layer and arrival version sit under each key, and the default sits above its values. The facts are unchanged.
- `scripts/_test/crew-guide.py` fails on a relative link in any built guide, and in the configuration reference on a table of more than four columns or a key table column with no width.
- The files attached to release v1.2 keep both faults until the guides are built for a new release.
