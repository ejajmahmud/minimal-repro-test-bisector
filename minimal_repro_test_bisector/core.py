"""Core Zeller ddmin delta-debugging and binary commit bisect algorithms."""
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

T = TypeVar("T")


class BisectError(ValueError):
    """Raised when inputs or initial oracle preconditions are invalid."""


class Verdict(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNRESOLVED = "unresolved"


class BisectMode(str, Enum):
    DDMIN = "ddmin"
    COMMIT_BISECT = "commit_bisect"


@dataclass
class ProbeRecord:
    """Single oracle invocation recorded during delta-debugging or bisect."""

    probe_id: int
    indices: Tuple[int, ...]
    verdict: Verdict
    cached: bool = False


@dataclass
class BisectResult:
    """Final minimization or regression-step localization report."""

    mode: BisectMode
    original_size: int
    minimal_indices: Tuple[int, ...]
    minimal_items: List[Any]
    reduction_ratio: float
    total_probes: int
    cache_hits: int
    one_minimal_verified: bool
    first_bad_index: Optional[int] = None
    last_good_index: Optional[int] = None
    budget_exhausted: bool = False
    history: List[ProbeRecord] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode.value,
            "original_size": self.original_size,
            "minimal_indices": list(self.minimal_indices),
            "minimal_items": self.minimal_items,
            "reduction_ratio": round(self.reduction_ratio, 4),
            "total_probes": self.total_probes,
            "cache_hits": self.cache_hits,
            "one_minimal_verified": self.one_minimal_verified,
            "first_bad_index": self.first_bad_index,
            "last_good_index": self.last_good_index,
            "budget_exhausted": self.budget_exhausted,
        }


def _coerce_verdict(raw: Any) -> Verdict:
    if isinstance(raw, Verdict):
        return raw
    if isinstance(raw, bool):
        return Verdict.FAIL if raw else Verdict.PASS
    raise BisectError(f"Oracle must return Verdict or bool, got {type(raw).__name__}")


class _MemoizedOracle:
    """Caches subset evaluations by canonical sorted index tuple."""

    def __init__(
        self,
        items: Sequence[Any],
        oracle: Callable[[List[Any]], Any],
        max_probes: Optional[int] = None,
    ) -> None:
        self.items = items
        self.oracle = oracle
        self.max_probes = max_probes
        self.cache: Dict[Tuple[int, ...], Verdict] = {}
        self.history: List[ProbeRecord] = []
        self.total_probes = 0
        self.cache_hits = 0
        self.budget_exhausted = False

    def test(self, indices: Tuple[int, ...]) -> Verdict:
        key = tuple(sorted(indices))
        if key in self.cache:
            self.cache_hits += 1
            verdict = self.cache[key]
            self.history.append(ProbeRecord(len(self.history) + 1, key, verdict, cached=True))
            return verdict

        if self.max_probes is not None and self.total_probes >= self.max_probes:
            self.budget_exhausted = True
            return Verdict.UNRESOLVED

        subset = [self.items[i] for i in key]
        verdict = _coerce_verdict(self.oracle(subset))
        self.total_probes += 1
        self.cache[key] = verdict
        self.history.append(ProbeRecord(len(self.history) + 1, key, verdict, cached=False))
        return verdict


class DeltaDebugger:
    """Implements Zeller and Hildebrandt's ddmin algorithm with memoization."""

    def minimize(
        self,
        items: Sequence[T],
        oracle: Callable[[List[T]], Any],
        max_probes: Optional[int] = None,
        verify_one_minimal: bool = True,
    ) -> BisectResult:
        n_total = len(items)
        if n_total == 0:
            raise BisectError("Cannot delta-debug an empty sequence")

        memo = _MemoizedOracle(items, oracle, max_probes=max_probes)
        all_indices = tuple(range(n_total))

        if memo.test(all_indices) != Verdict.FAIL:
            raise BisectError("Full input sequence does not reproduce failure")

        # Edge case: even empty input reproduces the failure.
        if memo.test(()) == Verdict.FAIL:
            return BisectResult(
                mode=BisectMode.DDMIN,
                original_size=n_total,
                minimal_indices=(),
                minimal_items=[],
                reduction_ratio=1.0,
                total_probes=memo.total_probes,
                cache_hits=memo.cache_hits,
                one_minimal_verified=True,
                budget_exhausted=memo.budget_exhausted,
                history=memo.history,
            )

        current: Tuple[int, ...] = all_indices
        granularity = 2

        while len(current) >= 2 and not memo.budget_exhausted:
            chunks = self._partition(current, granularity)
            reduced = False

            # 1. Try each chunk independently (aggressive reduction).
            for chunk in chunks:
                if memo.budget_exhausted:
                    break
                if memo.test(chunk) == Verdict.FAIL:
                    current = chunk
                    granularity = 2
                    reduced = True
                    break

            if reduced:
                continue

            # 2. Try each complement (remove one chunk at a time).
            if len(chunks) > 2:
                for chunk in chunks:
                    if memo.budget_exhausted:
                        break
                    chunk_set = set(chunk)
                    complement = tuple(idx for idx in current if idx not in chunk_set)
                    if complement and memo.test(complement) == Verdict.FAIL:
                        current = complement
                        granularity = max(granularity - 1, 2)
                        reduced = True
                        break

            if reduced:
                continue

            if granularity >= len(current):
                break
            granularity = min(len(current), granularity * 2)

        one_minimal_verified = False
        if verify_one_minimal and not memo.budget_exhausted:
            one_minimal_verified = True
            for idx in current:
                if memo.budget_exhausted:
                    one_minimal_verified = False
                    break
                without = tuple(i for i in current if i != idx)
                if memo.test(without) == Verdict.FAIL:
                    one_minimal_verified = False
                    break

        minimal_items = [items[i] for i in current]
        reduction_ratio = (n_total - len(current)) / float(n_total)
        return BisectResult(
            mode=BisectMode.DDMIN,
            original_size=n_total,
            minimal_indices=current,
            minimal_items=minimal_items,
            reduction_ratio=reduction_ratio,
            total_probes=memo.total_probes,
            cache_hits=memo.cache_hits,
            one_minimal_verified=one_minimal_verified,
            budget_exhausted=memo.budget_exhausted,
            history=memo.history,
        )

    @staticmethod
    def _partition(indices: Tuple[int, ...], n: int) -> List[Tuple[int, ...]]:
        k = min(n, len(indices))
        size = len(indices)
        chunks: List[Tuple[int, ...]] = []
        start = 0
        for i in range(k):
            end = start + (size // k) + (1 if i < (size % k) else 0)
            if end > start:
                chunks.append(indices[start:end])
            start = end
        return chunks


class CommitBisector:
    """Binary search over ordered agent steps or commits to find the first bad index."""

    def bisect(
        self,
        steps: Sequence[T],
        oracle: Callable[[T, int], Any],
        max_probes: Optional[int] = None,
    ) -> BisectResult:
        n_total = len(steps)
        if n_total == 0:
            raise BisectError("Cannot bisect an empty sequence of steps")

        cache: Dict[int, Verdict] = {}
        history: List[ProbeRecord] = []
        total_probes = 0
        cache_hits = 0
        budget_exhausted = False

        def probe(idx: int) -> Verdict:
            nonlocal total_probes, cache_hits, budget_exhausted
            if idx in cache:
                cache_hits += 1
                v = cache[idx]
                history.append(ProbeRecord(len(history) + 1, (idx,), v, cached=True))
                return v
            if max_probes is not None and total_probes >= max_probes:
                budget_exhausted = True
                return Verdict.UNRESOLVED
            v = _coerce_verdict(oracle(steps[idx], idx))
            total_probes += 1
            cache[idx] = v
            history.append(ProbeRecord(len(history) + 1, (idx,), v, cached=False))
            return v

        low = 0
        high = n_total - 1
        last_good: Optional[int] = None
        first_bad: Optional[int] = None

        if probe(high) != Verdict.FAIL:
            raise BisectError("Final step does not fail; nothing to bisect")
        first_bad = high

        if n_total == 1:
            return BisectResult(
                mode=BisectMode.COMMIT_BISECT,
                original_size=1,
                minimal_indices=(0,),
                minimal_items=[steps[0]],
                reduction_ratio=0.0,
                total_probes=total_probes,
                cache_hits=cache_hits,
                one_minimal_verified=True,
                first_bad_index=0,
                last_good_index=None,
                budget_exhausted=budget_exhausted,
                history=history,
            )

        if probe(low) == Verdict.FAIL:
            return BisectResult(
                mode=BisectMode.COMMIT_BISECT,
                original_size=n_total,
                minimal_indices=(0,),
                minimal_items=[steps[0]],
                reduction_ratio=(n_total - 1) / float(n_total),
                total_probes=total_probes,
                cache_hits=cache_hits,
                one_minimal_verified=True,
                first_bad_index=0,
                last_good_index=None,
                budget_exhausted=budget_exhausted,
                history=history,
            )
        if cache.get(low) == Verdict.PASS:
            last_good = low

        while low + 1 < high and not budget_exhausted:
            mid = (low + high) // 2
            verdict = probe(mid)
            if verdict == Verdict.UNRESOLVED:
                # Search outward around midpoint for a resolved step.
                resolved_mid: Optional[int] = None
                for offset in range(1, max(mid - low, high - mid)):
                    for cand in (mid - offset, mid + offset):
                        if low < cand < high and cand not in cache and not budget_exhausted:
                            cv = probe(cand)
                            if cv in (Verdict.PASS, Verdict.FAIL):
                                resolved_mid = cand
                                verdict = cv
                                break
                    if resolved_mid is not None or budget_exhausted:
                        break
                if resolved_mid is None:
                    break
                mid = resolved_mid

            if verdict == Verdict.FAIL:
                high = mid
                first_bad = mid
            elif verdict == Verdict.PASS:
                low = mid
                last_good = mid

        return BisectResult(
            mode=BisectMode.COMMIT_BISECT,
            original_size=n_total,
            minimal_indices=(first_bad,) if first_bad is not None else (),
            minimal_items=[steps[first_bad]] if first_bad is not None else [],
            reduction_ratio=(n_total - 1) / float(n_total),
            total_probes=total_probes,
            cache_hits=cache_hits,
            one_minimal_verified=True,
            first_bad_index=first_bad,
            last_good_index=last_good,
            budget_exhausted=budget_exhausted,
            history=history,
        )


class ReproBisectEngine:
    """Unified facade for ddmin input minimization and binary step bisection."""

    def __init__(self) -> None:
        self._ddmin = DeltaDebugger()
        self._bisector = CommitBisector()

    def ddmin(
        self,
        items: Sequence[T],
        oracle: Callable[[List[T]], Any],
        max_probes: Optional[int] = None,
    ) -> BisectResult:
        return self._ddmin.minimize(items, oracle, max_probes=max_probes)

    def ddmin_lines(
        self,
        text: str,
        oracle: Callable[[str], Any],
        max_probes: Optional[int] = None,
    ) -> BisectResult:
        lines = text.splitlines()
        return self._ddmin.minimize(
            lines,
            lambda sub: oracle("\n".join(sub)),
            max_probes=max_probes,
        )

    def bisect_steps(
        self,
        steps: Sequence[T],
        oracle: Callable[[T, int], Any],
        max_probes: Optional[int] = None,
    ) -> BisectResult:
        return self._bisector.bisect(steps, oracle, max_probes=max_probes)
