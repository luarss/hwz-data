import base64
import io
import time

import requests
from PIL import Image

BASE = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"
MODELS = (
    "Qwen3.5-397B-A17B",
    "Qwen3.6-27B",
    "Qwen3.8-27B",
    "Qwen2.5-VL-72B-Instruct",
    "Qwen3.5-9B",
    "gemma-4-26b-a4b",
    "gpt-oss-120b",
    "gpt-oss-20b",
    "Meta-Llama-3_3-70B-Instruct",
    "Mistral-Small-3.2-24B-Instruct-2506",
    "nemotron3-omni-30b",
)

buffer = io.BytesIO()
Image.new("RGB", (400, 400), "white").save(buffer, format="PNG")
image = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
long_text = "Reply with the word ok.\n" + "ASUS PRIME B850M-A  $199\n" * 800
cases = {
    "long_text": long_text,
    "image": [
        {"type": "text", "text": "Reply with the word ok."},
        {"type": "image_url", "image_url": {"url": image}},
    ],
}

for round_number in (1, 2):
    for name, content in cases.items():
        for model in MODELS:
            response = requests.post(
                f"{BASE}/chat/completions",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": content}],
                    "max_tokens": 16,
                },
                timeout=120,
            )
            detail = response.text[:160].replace("\n", " ") if not response.ok else ""
            print(f"PROBE r{round_number} {name} {model} {response.status_code} {detail}", flush=True)
        time.sleep(65)
