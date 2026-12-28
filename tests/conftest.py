import pytest

from paylimbo.engine import Engine


@pytest.fixture(scope="session")
def upi():
    return Engine("upi")


@pytest.fixture(scope="session")
def rzp():
    return Engine("razorpay")
