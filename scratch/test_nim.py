import os
import sys
import time
from openai import OpenAI

api_key = os.environ.get("NVIDIA_API_KEY")
if not api_key:
    print("NVIDIA_API_KEY not set")
    sys.exit(1)

client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=api_key,
    timeout=15.0
)

print("Calling completions API...")
try:
    start = time.time()
    response = client.chat.completions.create(
        model="meta/llama-3.1-8b-instruct",
        messages=[{"role": "user", "content": "Write hello world in Python"}],
        max_tokens=100
    )
    print(f"Success in {time.time() - start:.2f}s:")
    print(response.choices[0].message.content)
except Exception as e:
    print(f"Error: {e}")
