# Direct-settlement profile ABI

For an asset that is already the settlement token, the SDK transport uses
`pair: null`; the compiled `AssetRoute.pair` field is `Vec<CodePin>` and
decodes to an empty vector:

```json
{
  "settlement": "settlement",
  "assets": [
    { "asset": "settlement", "pair": null }
  ]
}
```

The deterministic `RouteProfile` XDR vector and this transport shape are
committed in [direct-settlement-profile.json](../evidence/direct-settlement-profile.json).
The ABI check verifies that the route asset equals the settlement address, the
contract vector has exactly one route with an empty `pair`, and the SDK
transport represents that pair as `null`. It also checks `AssetRoute.pair`
remains `Vec<CodePin>` against the guard and the public compiled-contract
vectors. The example is a transport-shape excerpt; `"settlement"` is a shared
label, not a literal address.

Check it alongside the guard and migration ABI shapes with:

```text
python3 -B scripts/check_abi_shapes.py
```

No contract field or wire type is changed by this example.
