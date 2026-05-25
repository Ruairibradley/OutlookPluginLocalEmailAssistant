"""
ollama_client.py

Ollama LLM inference client, handles the communication with the locally running Ollama server to generate answers from RAG prompts.
Ollama runs entirely on device, so email content passed in the prompt never leaves the user's machine.
Alongside generatingn text, this module monitors CPU and memory usage during inference using a background thread. These resource
measurements are recorded with inference latency for performance analysis.

Streaming is used for the Ollama API call so the connection doesn't time out
on slower hardware where generation may take several seconds.

Configuration via environment variables:
OLLAMA_HOST: base URL of the local Ollama server, defaults to http://127.0.0.1:11434.
OLLAMA_MODEL: model to use for generation, defaults to qwen2.5:3b.

Prerequisites:
Ollama must be installed and running locally, and the configured model
must be pulled before first use with: ollama pull qwen2.5:3b
"""

import os
import requests
import json
import time
import psutil
import threading
from typing import Dict, Any, Tuple

from .timing_utils import timer


# read Ollama connection config from environment at import time
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")


def monitor_usage(stop_event: threading.Event, samples: list) -> None:
    """
    Background thread that polls CPU and memory usage at 200ms intervals. Runs alongside LLM inference so resource usage can be measured without
    blocking generation. Samples are appended to the shared list as (timestamp, cpu_percent, mem_mb) tuples and processed after inference ends.
    CPU is measured across all cores via psutil, memory as RSS in MB.
    """
    process = psutil.Process(os.getpid())
    while not stop_event.is_set():
        cpu = psutil.cpu_percent(interval=0.2)
        mem = process.memory_info().rss / (1024 * 1024)  # bytes to MB
        samples.append((time.time(), cpu, mem))
        time.sleep(0.2)


def generate(
    prompt: str,
    max_tokens: int = 180,
    log_timings: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """
    Generate a text response from the local Ollama LLM.

    Sends the prompt to the Ollama streaming API, accumulates the response
    tokens, and monitors CPU and memory usage throughout via a background
    thread. Returns a graceful error string rather than raising if Ollama
    is unreachable, so the API endpoint can still return a structured response.

    Generation uses temperature=0.4 for factual consistency and top_p=0.9
    for nucleus sampling. Higher temperature values increase creativity but
    reduce accuracy for an email Q&A use case, so keeping it low is intentional for more direct answers.

    Returns a tuple of the generated answer string and a timings dict
    containing llm_inference_ms, avg_cpu_percent, peak_cpu_percent,
    peak_mem_mb, model name and timestamp.
    """
    timings: Dict[str, Any] = {}
    samples = []

    # start the resource monitor before inference to capture the full duration
    stop_event = threading.Event()
    t = threading.Thread(target=monitor_usage, args=(stop_event, samples))
    t.start()

    output = ""

    with timer(timings, "llm_inference_ms"):
        try:
            with requests.post(
                f"{OLLAMA_HOST}/api/generate",
                json={
                    "model": OLLAMA_MODEL,
                    "prompt": prompt,
                    "stream": True,
                    "options": {
                        "num_predict": max_tokens,
                        "temperature": 0.4,
                        "top_p": 0.9,
                    },
                },
                stream=True,
                timeout=120,  # generous timeout for slower hardware
            ) as r:
                r.raise_for_status()
                # accumulate streamed response tokens as they arrive
                for line in r.iter_lines():
                    if not line:
                        continue
                    try:
                        data = json.loads(line.decode("utf-8"))
                    except json.JSONDecodeError:
                        continue
                    if "response" in data:
                        output += data["response"]
                    if data.get("done", False):
                        break
        except Exception as e:
            # return a graceful error string rather than crashing the endpoint
            output = f"[Error contacting Ollama: {e}]"

    # stop the monitor thread and wait for it to finish cleanly
    stop_event.set()
    t.join()

    if samples:
        avg_cpu = sum(s[1] for s in samples) / len(samples)
        peak_cpu = max(s[1] for s in samples)
        peak_mem = max(s[2] for s in samples)
        timings["avg_cpu_percent"] = round(avg_cpu, 1)
        timings["peak_cpu_percent"] = round(peak_cpu, 1)
        timings["peak_mem_mb"] = round(peak_mem, 1)

    timings["model"] = OLLAMA_MODEL
    timings["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    if log_timings:
        with open("latency_log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"event": "llm", **timings}) + "\n")

    return output.strip(), timings