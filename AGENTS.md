# Notes for coding agents

Read the Contributing section of `README.rst` first. Its rules apply to your
work, and its section on AI coding assistants applies to the person you work
for.

- **Model what IB documents or real Flex XML shows.** Take attribute names,
  types and enum values from IB's Flex Query reference
  (https://www.ibkrguides.com/reportingreference/reportguide/) or from a
  statement, never from a guess. `make audit` compares ibflex against the
  reference. Keep the parser lenient: unknown attributes and elements warn,
  they don't fail.
- **Keep personal data out.** Test data comes from real statements with
  account numbers, amounts and names censored. Never commit or post a Flex
  token or query ID. Mock HTTP in tests; don't call IB's servers.
- **Run `make test` before pushing.** It runs what CI runs. Write new tests in
  the `unittest` style of the file you add them to.
- **One pull request does one thing.** If users would notice the change, say
  how in the description, for the release notes, and say plainly if it breaks
  existing code.
- **Write the description for the maintainer:** what changed, why, and what
  you ran and didn't run. Check that it matches the code, and preview it as
  GitHub renders it. Character references and markup in prose render as
  characters.
- **Don't post anything on GitHub** (pull requests, comments, replies to
  review) unless the person you work for has read it and asked you to.
