import json
import sys

print(json.dumps({'is_error': False, 'result': '', 'structured_output': {'args': sys.argv[1:], 'prompt': sys.stdin.read()}}))
