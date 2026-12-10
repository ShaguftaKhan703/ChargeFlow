"""Recovery exercises must refuse either real application store."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from recovery_check import recover


@pytest.mark.parametrize("database,network",[
    ("postgres-0","chargeflow"),
    ("chargeflow-postgres-1","chargeflow_default"),
    ("postgres-0","chargeflow-isolated-fake"),
])
def test_recovery_refuses_non_disposable_stores(database,network,tmp_path):
    with pytest.raises(ValueError,match="disposable"):
        recover(database,network,{}, {}, {}, [], "http://127.0.0.1:18081",tmp_path)
    assert not list(tmp_path.iterdir())
