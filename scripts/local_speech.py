"""Isolated local inference using an existing Whisper installation."""
import sys
import os

# Hold the model file lock across API workers and Streamlit on the same Linux host.
if sys.platform.startswith("linux"):
    import fcntl
    lock = open(os.path.join(sys.argv[1],"model.safetensors"),"rb")
    fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)

import numpy as np
import torch
from transformers import WhisperForConditionalGeneration, WhisperProcessor

torch.set_num_threads(2)
path = sys.argv[1]
processor = WhisperProcessor.from_pretrained(path, local_files_only=True)
model = WhisperForConditionalGeneration.from_pretrained(path, local_files_only=True, use_safetensors=True).eval()

def recognize(raw):
    audio = np.frombuffer(raw, dtype="<f4").copy()
    inputs = processor.feature_extractor(audio, sampling_rate=16000, return_tensors="pt", return_attention_mask=True)
    with torch.inference_mode():
        ids = model.generate(**inputs, language="bn", task="transcribe", max_new_tokens=160, num_beams=3, do_sample=False)
    return processor.batch_decode(ids, skip_special_tokens=True)[0].strip()


if "--worker" in sys.argv[2:]:
    import json
    def serve_one():
        header=sys.stdin.buffer.read(4)
        if not header:
            return False
        size=int.from_bytes(header,"big")
        if len(header)!=4 or not 0 < size <= 1280000 or size%4:
            raise ValueError("Invalid frame")
        data=sys.stdin.buffer.read(size)
        if len(data)!=size:
            raise EOFError
        print(json.dumps(recognize(data)),flush=True)
        return True

    while serve_one():
        pass
else:
    print(recognize(sys.stdin.buffer.read()))
