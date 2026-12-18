"""Choosing a local model backend, checking its files by content, and loading it once."""

import hashlib
import os
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from openskydive_bridge import locate_weights
from openskydive_bridge.locate_model import (
    REPO,
    REVISION,
    WEIGHTS_FILE,
    BackendError,
    Located,
    NotNow,
    OnFirstUse,
    Unavailable,
    choose,
    hub_cache,
    weights_folder,
)
from openskydive_bridge.locate_weights import Pinned, WeightsError, stage, verify

CONTENT = {WEIGHTS_FILE: b"weights", "config.json": b'{"a": 1}', "tokenizer.json": b'{"t": 2}'}
MANIFEST = {name: Pinned(len(data), hashlib.sha256(data).hexdigest()) for name, data in CONTENT.items()}


def snapshot(root: Path, content=None, *, linked=True) -> dict:
    """A Hugging Face cache laid out as hf download leaves it (files linked to blobs), with tiny files."""
    content = {**CONTENT, **(content or {})}
    repo = root / f"models--{REPO.replace('/', '--')}"
    folder = repo / "snapshots" / REVISION
    folder.mkdir(parents=True)
    (repo / "blobs").mkdir()
    for name, data in content.items():
        if linked:
            blob = MANIFEST[name].sha256  # the cache names a blob by its hash: trusting the name is not enough
            (repo / "blobs" / blob).write_bytes(data)
            os.symlink(f"../../blobs/{blob}", folder / name)
        else:
            (folder / name).write_bytes(data)
    return {"HF_HUB_CACHE": str(root), "XDG_CACHE_HOME": str(root / "own")}


def every(name):
    return True


def pick(env, system="darwin", machine="arm64", installed=every, version=lambda name: "5.27.1", gpu=lambda: True):
    return choose(env, system=system, machine=machine, installed=installed, manifest=MANIFEST, version=version,
                  gpu=gpu)


def test_the_hub_cache_is_found_as_huggingface_hub_finds_it(tmp_path):
    assert hub_cache({"HF_HUB_CACHE": str(tmp_path)}) == tmp_path
    assert hub_cache({"HF_HOME": str(tmp_path)}) == tmp_path / "hub"
    assert hub_cache({}) == Path.home() / ".cache" / "huggingface" / "hub"


def test_apple_silicon_with_mlx_gets_the_mlx_backend_unloaded(tmp_path):
    backend = pick(snapshot(tmp_path))
    assert isinstance(backend, OnFirstUse) and backend.name == "gui-actor-2b-mlx" and not backend.loaded


def test_linux_windows_and_macs_without_mlx_get_pytorch_where_it_is_installed(tmp_path):
    env = snapshot(tmp_path)
    for system, machine in (("linux", "aarch64"), ("linux", "x86_64"), ("win32", "AMD64"), ("darwin", "x86_64")):
        assert pick(env, system, machine).name == "gui-actor-2b-torch"
    assert pick(env, installed=lambda name: name != "mlx_vlm").name == "gui-actor-2b-torch"


def test_a_backend_can_be_named(tmp_path):
    env = snapshot(tmp_path)
    assert pick({**env, "OPENSKYDIVE_LOCATE_BACKEND": "torch"}).name == "gui-actor-2b-torch"
    found = pick({**env, "OPENSKYDIVE_LOCATE_BACKEND": "mlx"}, "linux", "aarch64")
    assert isinstance(found, Unavailable) and "MLX needs Apple silicon" in found.reason
    assert isinstance(pick({**env, "OPENSKYDIVE_LOCATE_BACKEND": "onnx"}), Unavailable)


def test_turned_off_means_unavailable_whatever_the_machine(tmp_path):
    env = snapshot(tmp_path)
    for value in ("off", "OFF", "0", "false", "no"):
        assert pick({**env, "OPENSKYDIVE_LOCATE": value}) == Unavailable("turned off with OPENSKYDIVE_LOCATE")


def test_with_no_backend_installed_it_says_why_for_each(tmp_path):
    found = pick(snapshot(tmp_path), "linux", "aarch64", installed=lambda name: name in ("numpy", "PIL"))
    assert found == Unavailable("no local model backend: MLX needs Apple silicon, not linux/aarch64; "
                                "PyTorch is not installed (torch, torchvision, transformers, safetensors missing)")


def test_numpy_and_pillow_count_as_needed(tmp_path):
    found = pick(snapshot(tmp_path), installed=lambda name: name not in ("numpy", "PIL"))
    assert isinstance(found, Unavailable)
    assert "MLX is not installed (numpy, Pillow missing)" in found.reason
    assert "PyTorch is not installed (numpy, Pillow missing)" in found.reason


def test_without_the_files_it_is_unavailable_and_nothing_is_downloaded(tmp_path):
    found = pick({"HF_HUB_CACHE": str(tmp_path)})
    assert isinstance(found, Unavailable) and "not on this machine" in found.reason
    assert list(tmp_path.iterdir()) == []


def test_a_file_of_another_size_is_refused_before_anything_is_read(tmp_path):
    found = pick(snapshot(tmp_path, {"config.json": b"{}"}))
    assert isinstance(found, Unavailable) and "config.json" in found.reason and "not the pinned" in found.reason


def test_a_folder_named_by_the_setting_is_used_instead_of_the_cache(tmp_path):
    env = snapshot(tmp_path / "cache")
    folder = Path(env["HF_HUB_CACHE"]) / f"models--{REPO.replace('/', '--')}" / "snapshots" / REVISION
    assert weights_folder({"OPENSKYDIVE_LOCATE_WEIGHTS": str(folder)}, MANIFEST) == folder
    assert isinstance(weights_folder({"OPENSKYDIVE_LOCATE_WEIGHTS": str(tmp_path / "none")}, MANIFEST), Unavailable)


# Content, not names: a blob named by the right hash, or a plain file, with other bytes of the same size.

@pytest.mark.parametrize("linked", [True, False])
def test_files_whose_content_is_not_the_pinned_one_do_not_load(tmp_path, monkeypatch, linked):
    loads = fake_backends(monkeypatch)
    env = snapshot(tmp_path, {WEIGHTS_FILE: b"WEIGHTS"}, linked=linked)
    backend = pick(env)
    with pytest.raises(BackendError, match="content differs"):
        backend.locate(None, "x")
    assert loads == []


def test_the_tokenizer_and_config_are_checked_too(tmp_path, monkeypatch):
    loads = fake_backends(monkeypatch)
    backend = pick(snapshot(tmp_path, {"tokenizer.json": b'{"t": 3}'}, linked=False))
    with pytest.raises(BackendError, match="tokenizer.json"):
        backend.load()
    assert loads == []


def test_the_pinned_files_load_from_a_folder_of_exactly_them(tmp_path, monkeypatch):
    loads = fake_backends(monkeypatch)
    env = snapshot(tmp_path)
    folder = locate_weights.folder_of(env)
    (folder / "extra.safetensors").write_bytes(b"not ours")  # a loader that globs must not see it
    (folder / "model.safetensors.index.json").write_text("{}")
    backend = pick(env)
    assert backend.locate(None, "x") == Located(1, 2, 0.5)
    (kind, staged), = loads
    assert kind == "mlx" and sorted(p.name for p in staged.iterdir()) == sorted(MANIFEST)
    assert all((staged / name).read_bytes() == data for name, data in CONTENT.items())


def test_a_checked_file_is_not_hashed_again_until_it_changes(tmp_path, monkeypatch):
    env = snapshot(tmp_path, linked=False)
    folder, record = locate_weights.folder_of(env), tmp_path / "verified.json"
    hashed = []
    real = locate_weights.sha256
    monkeypatch.setattr(locate_weights, "sha256", lambda path: hashed.append(path.name) or real(path))
    verify(folder, record, MANIFEST)
    verify(folder, record, MANIFEST)
    assert sorted(hashed) == sorted(MANIFEST)
    hashed.clear()
    (folder / "config.json").write_bytes(b'{"a": 2}')  # same size, other content, a new modification time
    os.utime(folder / "config.json", ns=(1, 1))
    with pytest.raises(WeightsError, match="config.json"):
        verify(folder, record, MANIFEST)
    assert hashed == ["config.json"]


def test_staging_removes_whatever_else_is_in_its_folder(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a").write_text("a")
    into = tmp_path / "staged"
    into.mkdir()
    (into / "old.safetensors").write_text("old")
    assert sorted(p.name for p in stage({"a": (source / "a").resolve()}, into).iterdir()) == ["a"]
    assert stage({"a": (source / "a").resolve()}, into) == into  # again: nothing to change


def fake_backends(monkeypatch):
    """Stand-ins for the MLX and PyTorch backend modules: record what they would load."""
    loads = []

    class Model:
        name = "stand-in"

        def __init__(self, kind, folder, timing=False):
            loads.append((kind, folder))
            self.timing = timing

        def locate(self, image, description):
            return Located(1, 2, 0.5)

    mlx = ModuleType("openskydive_bridge.gui_actor_mlx")
    mlx.GuiActorMLX = lambda folder, timing=False: Model("mlx", folder, timing)
    torch_backend = ModuleType("openskydive_bridge.gui_actor_torch")
    torch_backend.GuiActorTorch = lambda folder, settings, torch: Model(("torch", settings), folder)
    monkeypatch.setitem(sys.modules, "openskydive_bridge.gui_actor_mlx", mlx)
    monkeypatch.setitem(sys.modules, "openskydive_bridge.gui_actor_torch", torch_backend)
    return loads


def fake_torch(free_gb):
    cuda = SimpleNamespace(is_available=lambda: True, device_count=lambda: 1, is_bf16_supported=lambda: True,
                           mem_get_info=lambda index: (int(free_gb[0] * 1e9), int(24e9)))
    return SimpleNamespace(cuda=cuda, backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)))


def test_pytorch_on_a_shared_card_waits_for_memory_instead_of_failing_for_good(tmp_path, monkeypatch):
    loads = fake_backends(monkeypatch)
    free = [3.0]
    monkeypatch.setitem(sys.modules, "torch", fake_torch(free))
    backend = pick({**snapshot(tmp_path), "OPENSKYDIVE_LOCATE_BACKEND": "torch"}, "linux", "aarch64")
    with pytest.raises(NotNow, match="only 3.0 GB free on cuda"):
        backend.locate(None, "x")
    assert backend.failed is None and loads == []
    free[0] = 10.0
    assert backend.locate(None, "x") == Located(1, 2, 0.5)
    (kind, settings), _ = loads[0]
    assert settings.device == "cuda" and settings.dtype == "bfloat16"


class Model:
    name = "stand-in"

    def locate(self, image, description):
        return Located(1, 2, 0.5)


def test_the_backend_loads_once_at_first_use_even_with_calls_at_once():
    loads = []

    def load():
        loads.append(1)
        time.sleep(0.05)
        return Model()

    backend = OnFirstUse("stand-in", load)
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(backend.locate(None, "x"))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert loads == [1] and backend.loaded and backend.load_ms is not None
    assert answers == [Located(1, 2, 0.5)] * 4


def test_a_failed_load_is_remembered_and_said_again_without_loading_again():
    loads = []

    def load():
        loads.append(1)
        raise KeyError("multi_patch_pointer_head.layer_norm.weight")

    backend = OnFirstUse("stand-in", load)
    for _ in range(3):
        with pytest.raises(BackendError, match="loading the model failed: KeyError"):
            backend.locate(None, "x")
    assert loads == [1] and not backend.loaded


def test_out_of_memory_while_loading_is_not_now_and_tried_again():
    attempts = []

    class OutOfMemoryError(RuntimeError):
        pass

    def load():
        attempts.append(1)
        if len(attempts) == 1:
            raise OutOfMemoryError("CUDA out of memory")
        return Model()

    backend = OnFirstUse("stand-in", load)
    with pytest.raises(NotNow, match="out of memory"):
        backend.load()
    assert backend.locate(None, "x") == Located(1, 2, 0.5) and attempts == [1, 1]


def test_pytorch_is_available_only_with_a_transformers_it_has_run_the_model_on(tmp_path):
    env = {**snapshot(tmp_path), "OPENSKYDIVE_LOCATE_BACKEND": "torch"}
    for good in ("5.27.1", "5.28.0", "5.99.0"):
        assert pick(env, "linux", "aarch64", version=lambda name, v=good: v).name == "gui-actor-2b-torch", good
    for bad in ("4.49.0", "4.52.4", "4.57.6", "5.0.0", "5.27.0", "6.0.0", None, "nonsense"):
        found = pick(env, "linux", "aarch64", version=lambda name, v=bad: v)
        assert isinstance(found, Unavailable) and "transformers" in found.reason, bad
    found = pick(env, "linux", "aarch64", version=lambda name: "4.57.6")
    assert found.reason.endswith("PyTorch backend needs transformers 5.27.1 or later before 6 (4.57.6 is installed)")


def test_running_out_of_memory_on_mps_or_the_cpu_is_tried_again_later():
    """MPS and the CPU say it in a RuntimeError, CUDA in its own error type: neither is remembered."""
    for error in (RuntimeError("MPS backend out of memory (MPS allocated: 9 GB)"),
                  RuntimeError("[enforce fail at alloc_cpu.cpp:117] DefaultCPUAllocator: not enough memory"),
                  MemoryError()):
        tries = []

        def load(error=error):
            tries.append(1)
            raise error

        backend = OnFirstUse("x", load)
        for _ in range(2):
            with pytest.raises(NotNow):
                backend.load()
        assert len(tries) == 2 and backend.failed is None


def test_pytorch_needs_torchvision_too_for_the_models_processor(tmp_path):
    """transformers' Qwen2-VL processor builds its video part with torchvision (4.57 and 5.27 both)."""
    env = {**snapshot(tmp_path), "OPENSKYDIVE_LOCATE_BACKEND": "torch"}
    found = pick(env, "linux", "aarch64", installed=lambda name: name != "torchvision")
    assert isinstance(found, Unavailable) and "torchvision missing" in found.reason


def test_a_machine_without_a_gpu_is_offered_locate_only_when_the_cpu_is_named(tmp_path):
    env = snapshot(tmp_path)
    for system, machine in (("win32", "AMD64"), ("linux", "x86_64")):
        found = pick(env, system, machine, gpu=lambda: False)
        assert isinstance(found, Unavailable) and "no GPU" in found.reason
        assert "OPENSKYDIVE_LOCATE_DEVICE=cpu" in found.reason and "1.9 s" in found.reason
        named = pick({**env, "OPENSKYDIVE_LOCATE_DEVICE": "cpu"}, system, machine, gpu=lambda: False)
        assert named.name == "gui-actor-2b-torch"
    assert pick(env, "linux", "aarch64", gpu=lambda: True).name == "gui-actor-2b-torch"


def test_a_gpu_is_looked_for_without_importing_torch():
    from openskydive_bridge.locate_model import gpu_present

    assert gpu_present("darwin", "arm64", which=lambda name: None)  # Apple silicon: MPS
    assert gpu_present("linux", "aarch64", which=lambda name: "/usr/bin/nvidia-smi" if name == "nvidia-smi" else None)
    assert not gpu_present("win32", "AMD64", which=lambda name: None)
    assert not gpu_present("darwin", "x86_64", which=lambda name: None)


@pytest.mark.parametrize("value, on", [("1", True), ("", False), ("0", False), ("yes", False)])
def test_the_timing_switch_reaches_the_mlx_backend_only_when_it_is_1(tmp_path, monkeypatch, value, on):
    fake_backends(monkeypatch)
    backend = pick({**snapshot(tmp_path), "OPENSKYDIVE_MODEL_TIMING": value})
    backend.locate(None, "x")
    assert backend.load().timing is on


def test_a_stopwatch_that_is_off_times_nothing_and_forces_nothing():
    from openskydive_bridge.locate_model import Stopwatch

    forced, clock = [], iter([10.0, 10.1, 10.4, 10.45]).__next__
    off = Stopwatch(False, lambda *arrays: forced.append(arrays), clock)
    off.start()
    off.lap("prep")
    off.lap("vision", "embeddings")
    assert off.parts() is None and forced == []
    on = Stopwatch(True, lambda *arrays: forced.append(arrays), clock)
    on.start()
    on.lap("prep")
    on.lap("vision", "embeddings")
    on.lap("head")
    assert on.parts() == {"entered": 10.0, "prep": 100.0, "vision": 300.0, "head": 50.0}
    assert forced == [("embeddings",)] and on.parts() is None  # taken once
    assert Located(1, 2, 0.5, parts={"prep": 1.0}) == Located(1, 2, 0.5)  # timing never changes an answer
