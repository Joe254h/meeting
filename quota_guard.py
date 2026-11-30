"""Read-only check of included ZeroGPU quota using the official Hub endpoint."""
import math
import requests


def require_gpu_quota(token, reservation):
    if not token:
        raise RuntimeError("Add HF_TOKEN to this Space's secrets with read access to the private GPU worker and Billing > Read billing usage and payment method status. Do not paste it into chat.")
    try:
        response = requests.get("https://huggingface.co/api/spaces/zero-gpu/quota",
            headers={"Authorization": "Bearer " + token}, timeout=(10, 20))
        if not response.ok:
            raise ValueError()
        data = response.json()
        base, remaining = float(data["base"]), float(data["current"])
        if not math.isfinite(base) or not math.isfinite(remaining) or base <= 0:
            raise ValueError()
    except (requests.RequestException, ValueError, KeyError, TypeError):
        raise RuntimeError("Could not verify included ZeroGPU quota. Check the token's read-usage permission or wait and retry. No GPU request was sent.") from None
    # Never treat prepaid credit as included allowance. Leave a 60-second margin.
    included = min(base, remaining)
    if included < reservation + 60:
        raise RuntimeError(f"Only {max(0,included)/60:.1f} included GPU minutes remain. This operation is paused; wait for the quota reset. Completed transcription chunks are retained.")
    return {"base_seconds": base, "remaining_seconds": max(0,included), "resets_at": data.get("resetsAt")}
