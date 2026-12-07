"""Smoke tests: the educational demos run and reach correct conclusions."""

import random

import pytest

import lwe_toy
import shor_sim


@pytest.mark.parametrize("N,factors", [(15, {3, 5}), (21, {3, 7}), (35, {5, 7}), (143, {11, 13})])
def test_shor_factors(N, factors):
    p, q = shor_sim.shor_factor(N, random.Random(N), verbose=False)
    assert {p, q} == factors


def test_lwe_demo_runs(capsys):
    lwe_toy.main()
    assert "recovered correctly" in capsys.readouterr().out
