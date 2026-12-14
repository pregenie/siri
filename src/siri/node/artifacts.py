"""Sovereign content-addressed P2P distribution for model weights & LoRA adapters.

Allows SIRI nodes to share base weights and trained LoRA adapters directly peer-to-peer
(LAN, local mirror, or community relay) with zero Hugging Face Hub or account lock-in:
- Every file and directory tree is addressed by deterministic SHA-256 (`ArtifactTreeManifest`)
- Safe path resolution strictly blocks directory traversal (`..`, absolute paths, symlinks)
- Multi-peer failover: if a peer is offline or serves tampered bytes, the puller rejects it
  and transparently falls back to the next peer until the exact expected `tree_sha256` passes
- Local cache check: if the verified tree already exists locally, zero network bytes are sent
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx
from pydantic import BaseModel, Field

from siri.node.network import in_process, session_hooks
from siri.node.p2p import SyncHttpClient
from siri.release.bundle import ArtifactTreeManifest, compute_artifact_tree_sha256


class ArtifactIntegrityError(PermissionError):
    """Raised when a downloaded artifact fails per-file or tree-level SHA-256 verification."""


class ArtifactPullResult(BaseModel):
    """Conclusive result of fetching and verifying a content-addressed artifact tree."""

    tree_sha256: str
    destination_dir: str
    source_peer: str
    cache_hit: bool = False
    file_count: int
    total_bytes: int
    peers_tried: list[str] = Field(default_factory=list)
    rejected_peers: dict[str, str] = Field(default_factory=dict)


class ContentAddressedArtifactStore:
    """In-memory index of local verified artifact trees served over /api/p2p/artifacts."""

    def __init__(self, roots: Sequence[Path] | None = None) -> None:
        self._roots_by_sha: dict[str, Path] = {}
        self._manifests_by_sha: dict[str, ArtifactTreeManifest] = {}
        for root in roots or ():
            if root.exists():
                self.register(root)

    def register(self, path: Path) -> ArtifactTreeManifest:
        """Hash and publish a local file or directory tree under its deterministic tree_sha256."""
        resolved = path.resolve()
        manifest = compute_artifact_tree_sha256(resolved)
        self._roots_by_sha[manifest.tree_sha256] = resolved
        self._manifests_by_sha[manifest.tree_sha256] = manifest
        return manifest

    def list_manifests(self) -> list[ArtifactTreeManifest]:
        return [self._manifests_by_sha[k] for k in sorted(self._manifests_by_sha)]

    def get_manifest(self, tree_sha256: str) -> ArtifactTreeManifest | None:
        return self._manifests_by_sha.get(tree_sha256)

    def resolve_file(self, tree_sha256: str, relative_path: str) -> tuple[Path, str]:
        """Safely resolve a file inside a registered artifact root and return (path, sha256)."""
        root = self._roots_by_sha.get(tree_sha256)
        manifest = self._manifests_by_sha.get(tree_sha256)
        if root is None or manifest is None:
            raise FileNotFoundError(f"Artifact tree '{tree_sha256}' not found on this node.")

        clean_rel = relative_path.strip("/")
        if not clean_rel or ".." in Path(clean_rel).parts or Path(clean_rel).is_absolute():
            raise PermissionError(f"Unsafe artifact relative path rejected: '{relative_path}'.")

        expected_entry = next(
            (entry for entry in manifest.files if entry.relative_path == clean_rel),
            None,
        )
        if expected_entry is None:
            raise FileNotFoundError(
                f"File '{clean_rel}' is not part of artifact tree '{tree_sha256}'."
            )

        if root.is_file():
            candidate = root
        else:
            candidate = (root / clean_rel).resolve()
            try:
                candidate.relative_to(root)
            except ValueError as exc:
                raise PermissionError(
                    f"Path traversal outside artifact root rejected: '{relative_path}'."
                ) from exc

        if not candidate.is_file():
            raise FileNotFoundError(f"Artifact file missing on disk: '{clean_rel}'.")

        return candidate, expected_entry.sha256


def _safe_stage_path(stage_root: Path, relative_path: str) -> Path:
    parts = Path(relative_path).parts
    if not relative_path or ".." in parts or Path(relative_path).is_absolute():
        raise ArtifactIntegrityError(f"Unsafe relative_path in peer manifest: '{relative_path}'.")
    target = (stage_root / relative_path).resolve()
    try:
        target.relative_to(stage_root.resolve())
    except ValueError as exc:
        raise ArtifactIntegrityError(
            f"Manifest path escapes staging root: '{relative_path}'."
        ) from exc
    return target


def pull_verified_artifact_from_peers(
    *,
    expected_tree_sha256: str,
    peer_urls: Sequence[str],
    dest_dir: Path,
    client_factory: Callable[[str], SyncHttpClient] | None = None,
    local_store: ContentAddressedArtifactStore | None = None,
    timeout_s: float = 30.0,
) -> ArtifactPullResult:
    """Fetch a content-addressed artifact tree from peers with full SHA-256 verification."""
    # 1. Zero-network local cache verification
    if dest_dir.exists():
        try:
            existing = compute_artifact_tree_sha256(dest_dir)
            if existing.tree_sha256 == expected_tree_sha256:
                if local_store is not None:
                    local_store.register(dest_dir)
                return ArtifactPullResult(
                    tree_sha256=expected_tree_sha256,
                    destination_dir=str(dest_dir),
                    source_peer="local_cache",
                    cache_hit=True,
                    file_count=existing.file_count,
                    total_bytes=existing.total_bytes,
                )
        except Exception:
            pass

    peers_tried: list[str] = []
    rejected_peers: dict[str, str] = {}

    for raw_peer in peer_urls:
        peer = raw_peer.rstrip("/")
        if not peer:
            continue
        peers_tried.append(peer)

        owned = client_factory is None
        client: SyncHttpClient = (
            in_process(client_factory(peer))
            if client_factory is not None
            else httpx.Client(
                trust_env=False, event_hooks=session_hooks(peer), base_url=peer, timeout=timeout_s
            )
        )
        try:
            m_resp = client.get(f"/api/p2p/artifacts/{expected_tree_sha256}/manifest")
            if m_resp.status_code != 200:
                rejected_peers[peer] = f"manifest_http_{m_resp.status_code}"
                continue

            manifest = ArtifactTreeManifest.model_validate(m_resp.json())
            if manifest.tree_sha256 != expected_tree_sha256:
                rejected_peers[peer] = "manifest_tree_sha256_mismatch"
                continue

            dest_dir.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="siri_artifact_stage_", dir=str(dest_dir.parent)
            ) as tmp_str:
                stage_root = Path(tmp_str)
                tampered_reason: str | None = None

                for entry in manifest.files:
                    target = _safe_stage_path(stage_root, entry.relative_path)
                    f_resp = client.get(
                        f"/api/p2p/artifacts/{expected_tree_sha256}/file/{entry.relative_path}"
                    )
                    if f_resp.status_code != 200:
                        tampered_reason = f"file_http_{f_resp.status_code}:{entry.relative_path}"
                        break
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(f_resp.content)
                    from siri.crypto_gate.post_quantum import compute_multihash_file

                    actual_mh = compute_multihash_file(target)
                    if actual_mh.sha256 != entry.sha256:
                        tampered_reason = f"file_sha256_mismatch:{entry.relative_path}"
                        break
                    if entry.sha3_256 and actual_mh.sha3_256 != entry.sha3_256:
                        tampered_reason = f"file_sha3_256_mismatch:{entry.relative_path}"
                        break
                    if entry.blake2b_256 and actual_mh.blake2b_256 != entry.blake2b_256:
                        tampered_reason = f"file_blake2b_256_mismatch:{entry.relative_path}"
                        break

                if tampered_reason is not None:
                    rejected_peers[peer] = tampered_reason
                    continue

                verified_manifest = compute_artifact_tree_sha256(stage_root)
                if verified_manifest.tree_sha256 != expected_tree_sha256:
                    rejected_peers[peer] = "final_tree_sha256_mismatch"
                    continue
                if (
                    manifest.tree_sha3_256
                    and verified_manifest.tree_sha3_256 != manifest.tree_sha3_256
                ):
                    rejected_peers[peer] = "final_tree_sha3_256_mismatch"
                    continue
                if (
                    manifest.tree_blake2b_256
                    and verified_manifest.tree_blake2b_256 != manifest.tree_blake2b_256
                ):
                    rejected_peers[peer] = "final_tree_blake2b_256_mismatch"
                    continue

                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                shutil.move(str(stage_root), str(dest_dir))

            if local_store is not None:
                local_store.register(dest_dir)

            return ArtifactPullResult(
                tree_sha256=expected_tree_sha256,
                destination_dir=str(dest_dir),
                source_peer=peer,
                cache_hit=False,
                file_count=manifest.file_count,
                total_bytes=manifest.total_bytes,
                peers_tried=peers_tried,
                rejected_peers=rejected_peers,
            )
        except Exception as exc:
            rejected_peers[peer] = f"error:{exc}"
            continue
        finally:
            if owned:
                client.close()

    raise ArtifactIntegrityError(
        f"Failed to pull verified artifact '{expected_tree_sha256}' from peers "
        f"{peers_tried}: {rejected_peers}"
    )
