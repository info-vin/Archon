"""Deterministic SVG logo generation. No network."""

import random

from src.server.services.marketing.logo_tool import LogoGenerator, generate_logo_svg


class _ScriptedRandom(random.Random):
    def __init__(self, _seed: int) -> None:
        super().__init__(1)
        self._shapes = ["circle", "rect", "poly", "ring", "hexagon", "crosshair"]
        self._shape_index = 0

    def randint(self, a: int, b: int) -> int:
        if (a, b) == (5, 10):
            return len(self._shapes)
        return a

    def choice(self, seq):  # type: ignore[no-untyped-def]
        if seq and seq[0] == "circle":
            shape = self._shapes[self._shape_index]
            self._shape_index += 1
            return shape
        return seq[0]

    def random(self) -> float:
        return 0.1 if self._shape_index % 2 else 0.9

    def uniform(self, a: float, b: float) -> float:
        return (a + b) / 2


def test_generate_svg_is_deterministic_and_draws_every_shape(monkeypatch) -> None:
    monkeypatch.setattr("src.server.services.marketing.logo_tool.random.Random", _ScriptedRandom)
    svg = LogoGenerator.generate_svg("archon", width=200, height=120)
    assert svg.startswith("<svg")
    assert 'width="200"' in svg
    assert svg.endswith("</svg>")
    for token in ("<circle", "<rect", "<polygon", "neon-glow", "cyber-grad", "#0b0c10"):
        assert token in svg
    assert generate_logo_svg("archon") == LogoGenerator.generate_svg("archon")


def test_same_seed_repeats_the_unscripted_drawing() -> None:
    first = generate_logo_svg("same-seed")
    second = generate_logo_svg("same-seed")
    assert first == second
    assert "<line" in first
