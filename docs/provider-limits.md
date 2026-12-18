# Provider limits

Probed 2026-12-17 by `scripts/probe_providers.py` with two requests of 8 output tokens each. Values are copied from the provider's responses; nothing here is assumed.

## Anthropic, `claude-haiku-5-5`

- HTTP status of the two requests: [200, 200]
- Token usage of one probe request: `{'input_tokens': 15, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0, 'cache_creation': {'ephemeral_5m_input_tokens': 0, 'ephemeral_1h_input_tokens': 0}, 'output_tokens': 4, 'output_tokens_details': {'thinking_tokens': 0}, 'service_tier': 'standard', 'inference_geo': 'global', 'speed': 'standard'}`

| Response header | Value |
|---|---|
| `anthropic-ratelimit-input-tokens-limit` | `2000000` |
| `anthropic-ratelimit-input-tokens-remaining` | `2000000` |
| `anthropic-ratelimit-input-tokens-reset` | `2026-12-17T19:32:30Z` |
| `anthropic-ratelimit-output-tokens-limit` | `400000` |
| `anthropic-ratelimit-output-tokens-remaining` | `400000` |
| `anthropic-ratelimit-output-tokens-reset` | `2026-12-17T19:32:30Z` |
| `anthropic-ratelimit-requests-limit` | `4000` |
| `anthropic-ratelimit-requests-remaining` | `3999` |
| `anthropic-ratelimit-requests-reset` | `2026-12-17T19:32:30Z` |
| `anthropic-ratelimit-tokens-limit` | `2400000` |
| `anthropic-ratelimit-tokens-remaining` | `2400000` |
| `anthropic-ratelimit-tokens-reset` | `2026-12-17T19:32:30Z` |

What the provider's model endpoint returns for this model:

- `type`: `model`
- `id`: `claude-haiku-5-5`
- `display_name`: `Claude Haiku 5.5`
- `created_at`: `2026-10-07T18:00:00Z`
- `line`: `haiku`
- `max_input_tokens`: `1000000`
- `max_tokens`: `128000`
- `capabilities`: `{'async_tools': {'supported': True}, 'batch': {'supported': True}, 'citations': {'supported': True}, 'code_execution': {'supported': True}, 'context_management': {'supported': True, 'clear_tool_uses_20250919': {'supported': True}, 'clear_thinking_20251015': {'supported': True}, 'compact_20260112': {'supported': True}}, 'effort': {'supported': True, 'low': {'supported': True}, 'medium': {'supported': True}, 'high': {'supported': True}, 'xhigh': {'supported': True}, 'max': {'supported': True}}, 'image_input': {'supported': True}, 'pdf_input': {'supported': True}, 'server_tools': {'supported': True, 'code_execution': {'supported': True}, 'web_search': {'supported': True}}, 'structured_outputs': {'supported': True}, 'thinking': {'supported': True, 'types': {'enabled': {'supported': False}, 'adaptive': {'supported': True}, 'disabled': {'supported': True}, 'between_tools': {'supported': False}}}}`
- `lifecycle`: `active`
- `deprecated_at`: `None`
- `retires_at`: `None`

Structured output: see `capabilities` above for what the provider reports. The application does not use it yet: it asks for JSON in the prompt and parses it (M6 task 4).

## Other providers

None is configured, so none was probed. The open-weight comparison arm (D-107) needs keys first.
