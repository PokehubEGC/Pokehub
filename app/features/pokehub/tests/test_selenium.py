import time

import pytest
from selenium.common.exceptions import NoSuchElementException

from app.environment.host import get_host_for_selenium_testing
from app.selenium.common import close_driver, initialize_driver

pytestmark = pytest.mark.e2e


def test_pokehub_upload_page():
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}/pokehub/upload")
        time.sleep(4)
        try:
            pass
        except NoSuchElementException:
            raise AssertionError("Test failed!")
    finally:
        close_driver(driver)
