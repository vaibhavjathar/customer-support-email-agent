"""One fixed MLX model shared by local applications. Requests run serially on Metal."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

MODEL = "mlx-community/Qwen2.5-1.5B-Instruct-4bit"


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(200, {"model": MODEL})

    def do_POST(self):
        if (self.path != "/v1/chat/completions" or self.headers.get("Origin")
                or self.headers.get_content_type() != "application/json"):
            return self.reply(403, {})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size < 65536:
                return self.reply(413, {})
            request = json.loads(self.rfile.read(size))
            messages = request["messages"]
            if request.get("model") != MODEL:
                return self.reply(400, {"error": "model mismatch"})
            prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            tokens = tokenizer.encode(prompt)
            if len(tokens) > 6000:
                return self.reply(413, {})
            output = generate(model, tokenizer, prompt=tokens, max_tokens=min(512, int(request["max_tokens"])),
                              sampler=make_sampler(temp=0.0))
            self.reply(200, {"model": MODEL, "choices": [{"message": {"content": output}}],
                             "usage": {"prompt_tokens": len(tokens), "completion_tokens": len(tokenizer.encode(output))}})
        except Exception as exc:
            self.reply(500, {"error": type(exc).__name__})


if __name__ == "__main__":
    from mlx_lm import load, generate
    from mlx_lm.sample_utils import make_sampler
    model, tokenizer = load(os.getenv("MLX_MODEL_DIR", MODEL))
    print("Model ready on 127.0.0.1:8090", flush=True)
    HTTPServer(("127.0.0.1", 8090), Handler).serve_forever()
