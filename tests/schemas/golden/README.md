# JSON Schema golden files

One `<schema_id>.v<N>.schema.json` per version of every schema in
`metarelay.schemas.MODULES`. `tests/schemas/test_modules.py` fails when the
export differs from these files, so a change to a schema shows up in review.

After changing a schema on purpose, regenerate them from the repository root:

```sh
rm -f tests/schemas/golden/*.schema.json
uv run metarelay schema export tests/schemas/golden
```

Empty until the first schema module lands (#9, #10).
