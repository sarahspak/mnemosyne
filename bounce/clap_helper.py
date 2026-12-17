"""Long-lived CLAP text encoder. clap.py starts it with the repo venv's python on the first search.

Protocol (one JSON object per line):
  stdout first line: {"ready": true, "device": "mps", "model": ...}
  stdin:  {"texts": ["dusty dub chords, tape hiss", ...]}
  stdout: {"emb": [[512 floats], ...]}        (unit length, same space as the audio windows)
It exits when stdin closes (i.e. when the server goes away).
"""
import json
import sys

MODEL = "laion/clap-htsat-unfused"


def main():
    out = sys.stdout
    sys.stdout = sys.stderr  # keep library chatter off the protocol channel
    import torch
    from transformers import ClapModel, ClapProcessor

    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    model = ClapModel.from_pretrained(MODEL).eval().to(dev)
    proc = ClapProcessor.from_pretrained(MODEL)
    out.write(json.dumps({"ready": True, "device": dev, "model": MODEL}) + "\n")
    out.flush()
    for line in sys.stdin:
        try:
            texts = json.loads(line)["texts"]
            inp = proc(text=texts, return_tensors="pt", padding=True, truncation=True, max_length=77)
            inp = {k: v.to(dev) for k, v in inp.items()}
            with torch.no_grad():
                e = model.get_text_features(**inp)
                e = getattr(e, "pooler_output", e)
                e = (e / e.norm(dim=-1, keepdim=True)).float().cpu().numpy()
            out.write(json.dumps({"emb": [[round(float(v), 6) for v in row] for row in e]}) + "\n")
        except Exception as ex:  # report, keep serving
            out.write(json.dumps({"error": repr(ex)}) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
