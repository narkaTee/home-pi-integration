# Integration development

Develop the integration through the [Home Pi repository](https://github.com/narkaTee/home-pi), where it is checked out as the `ha-integration/` submodule. This separate repository is used to publish the integration through the Home Assistant Marketplace.

## Protocol schemas and fixtures

Edit the source schemas and JSON fixtures in the [Home Pi protocol package](https://github.com/narkaTee/home-pi/tree/main/packages/protocol). With the integration submodule initialized, run `npm run generate -w @home-pi/protocol` from the Home Pi repository root. Do not edit the generated copies here directly.

## Tests and checks

Coding agents should follow the [Home Pi development guide](https://github.com/narkaTee/home-pi/blob/main/DEVELOPMENT.md).
Humans can read on 🙃

If you are working in a standalone integration checkout, run these commands from its root with [uv](https://docs.astral.sh/uv/):

```sh
uv run --locked pytest
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked pyright
```
