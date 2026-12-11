import json
import os

BILLING_VARIABLES = (
    'ANTHROPIC_API_KEY',
    'ANTHROPIC_AUTH_TOKEN',
    'ANTHROPIC_BASE_URL',
    'CLAUDE_CODE_USE_BEDROCK',
    'CLAUDE_CODE_USE_VERTEX',
)

print(
    json.dumps(
        {
            'is_error': False,
            'result': '',
            'structured_output': {name: name in os.environ for name in BILLING_VARIABLES},
        }
    )
)
