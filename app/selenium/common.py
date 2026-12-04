"""Product-local selenium driver helpers.

Kept in the product (not from splent_framework) because diverso runs e2e tests
through a Selenium Grid (selenium-hub) with both Chrome and Firefox, switchable
via ``rosemary selenium --driver``. The framework's helper only spins up a local
Chrome driver, which does not cover this topology.
"""

import os

from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.firefox.service import Service as FirefoxService
from webdriver_manager.chrome import ChromeDriverManager
from webdriver_manager.firefox import GeckoDriverManager

from app.environment.host import get_host_for_selenium_testing


def get_service_driver():
    return os.environ.get("SERVICE_DRIVER", "firefox")


def set_service_driver(driver="firefox"):
    os.environ["SERVICE_DRIVER"] = driver


def initialize_driver(*, enable_downloads=False):
    # Initialise the browser using WebDriver Manager
    working_dir = os.environ.get("WORKING_DIR", None)
    selenium_hub_url = "http://selenium-hub:4444/wd/hub"
    if working_dir == "/workspace/":
        if get_service_driver() == "chrome":
            options = webdriver.ChromeOptions()
            if enable_downloads:
                # Chrome blocks ZIP downloads over the test container's HTTP origin.
                origin = get_host_for_selenium_testing()
                options.add_argument(f"--unsafely-treat-insecure-origin-as-secure={origin}")
        elif get_service_driver() == "firefox":
            options = webdriver.FirefoxOptions()
        else:
            raise Exception("Driver not supported")
        if enable_downloads:
            options.enable_downloads = True
        driver = webdriver.Remote(command_executor=selenium_hub_url, options=options)
    elif working_dir == "":
        if get_service_driver() == "chrome":
            options = webdriver.ChromeOptions()
            # A fixed, desktop-sized window keeps the responsive layout stable
            # (under a virtual display the default window is small and the fixed
            # header ends up covering the elements the tests click).
            options.add_argument("--window-size=1920,1080")
            service = ChromeService(ChromeDriverManager().install())
            # if chromeDriverManager does not work for you, uncomment line 23 and comment line 21
            # service = ChromeService('/usr/bin/chromedriver')
            driver = webdriver.Chrome(service=service, options=options)
        elif get_service_driver() == "firefox":
            options = webdriver.FirefoxOptions()
            # Initialize the service and the driver.
            service = FirefoxService(GeckoDriverManager().install())
            # if chromeDriverManager does not work for you, uncomment line 30 and comment line 28
            # service = FirefoxService('/snap/bin/geckodriver')
            driver = webdriver.Firefox(service=service, options=options)
        else:
            raise Exception("Driver not supported")
    else:
        raise Exception("Working dir not supported")
    return driver


def close_driver(driver):
    driver.quit()
