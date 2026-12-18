"""Exits non-zero unless this Python can run the agent, its native helper and the bridge's MCP server, and
every module of the packages the app runs its own code from imports (openskydive_bridge.doctor.runtime_problem).

Run it with PYTHONPATH set to the bridge folder being checked.
"""

import importlib
import os
import platform
import subprocess
import sys

from openskydive_bridge.doctor import runtime_problem

problem = runtime_problem(importlib.import_module)
if problem:
    sys.exit(problem)
print(f"The agent runtime is ready: {sys.prefix}")

if sys.platform == "darwin" and platform.machine() == "arm64":
    # The local model's MLX backend is in the runtime on Apple silicon (bundle-runtime.sh); the weights are not.
    try:
        # What gui_actor_mlx loads: mlx_vlm.load builds Qwen2-VL and its processor; the prompt cache after it.
        for name in ("mlx_vlm", "mlx_vlm.utils", "mlx_vlm.models.qwen2_vl", "mlx_vlm.models.cache",
                     "openskydive_bridge.gui_actor_mlx"):
            importlib.import_module(name)
        from transformers import AutoProcessor  # noqa: F401  (mlx_vlm.load's processor)
    except ImportError as error:
        sys.exit(f"the local model's MLX backend does not load: {error}")
    print("The local model's MLX backend loads (its weights are downloaded by the user).")

if os.environ.get("OPENSKYDIVE_CHECK_SCREEN_STREAM"):
    # In the built app: the bridge sees the app's own helper, and it runs. (Not copied to Application Support here:
    # that happens on the user's machine, on first use.)
    from openskydive_bridge import screen_stream

    helper = screen_stream.bundled_helper()
    if helper is None or not os.access(helper, os.X_OK):
        sys.exit(f"the bridge does not see the app's screen stream helper ({helper})")
    if screen_stream.helper_path() != screen_stream.support_helper():
        sys.exit(f"in the app the bridge would run {screen_stream.helper_path()}, not its Application Support copy")
    subprocess.run([str(helper), "--list-displays"], check=True, capture_output=True, timeout=20)
    print(f"The screen stream helper runs: {helper}")
