from zipfile import ZipFile

import pytest
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from app.environment.host import get_host_for_selenium_testing
from app.selenium.common import close_driver, initialize_driver

pytestmark = pytest.mark.e2e


def test_download_models_from_dataset_and_explore(tmp_path):
    driver = initialize_driver(enable_downloads=True)
    try:
        host = get_host_for_selenium_testing()
        wait = WebDriverWait(driver, 20, ignored_exceptions=(StaleElementReferenceException,))
        dataset_button = (By.ID, "workbench-cart-button")
        count = (By.ID, "model-cart-count")
        driver.get(f"{host}/doi/10.1234/dataset3/files/file7.uvl")
        downloads = (
            By.CSS_SELECTOR,
            '[title="Total downloads (unique)"], [data-bs-original-title="Total downloads (unique)"]',
        )
        before = int(wait.until(EC.visibility_of_element_located(downloads)).text.split()[0])
        wait.until(EC.element_to_be_clickable(dataset_button)).click()
        wait.until(EC.text_to_be_present_in_element(count, "1"))
        wait.until(EC.element_to_be_clickable(dataset_button)).click()
        wait.until(EC.text_to_be_present_in_element(count, "0"))
        wait.until(EC.element_to_be_clickable(dataset_button)).click()
        wait.until(EC.text_to_be_present_in_element(count, "1"))

        driver.get(f"{host}/explore")
        driver.find_element(By.ID, "search-query").send_keys("file4.uvl")
        explore_button = (
            By.XPATH,
            "//div[@id='results-container']//div[contains(@class,'card-body')]"
            "[.//h2/a[normalize-space()='file4.uvl']]//button[@data-model-cart-id]",
        )

        def click_explore_model(browser):
            button = EC.element_to_be_clickable(explore_button)(browser)
            if not button:
                return False
            # Centre the button first: after the previous toggle it can sit right
            # under the fixed header, which would receive the click instead.
            browser.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
            button.click()
            return True

        wait.until(click_explore_model)
        wait.until(EC.text_to_be_present_in_element(count, "2"))
        wait.until(click_explore_model)
        wait.until(EC.text_to_be_present_in_element(count, "1"))
        wait.until(click_explore_model)
        wait.until(EC.text_to_be_present_in_element(count, "2"))

        driver.find_element(By.ID, "model-cart-link").click()
        icon = wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "#model-cart-link .bi-cart")))
        assert driver.execute_script("return getComputedStyle(arguments[0], '::before').content", icon) != "none"
        cart = (By.ID, "model-cart-files")
        wait.until(EC.text_to_be_present_in_element(cart, "file7.uvl"))
        wait.until(EC.text_to_be_present_in_element(cart, "file4.uvl"))
        assert driver.get_cookie("file_download_cookie") is None
        wait.until(EC.element_to_be_clickable((By.LINK_TEXT, "Download models"))).click()
        wait.until(EC.text_to_be_present_in_element(count, "0"))
        wait.until(EC.visibility_of_element_located((By.ID, "model-cart-empty")))
        assert not driver.find_elements(By.CSS_SELECTOR, "[data-model-cart-row]")
        assert not driver.find_element(By.ID, "model-cart-download").is_displayed()
        assert driver.get_cookie("file_download_cookie")
        if driver.capabilities.get("se:downloadsEnabled"):
            wait.until(lambda browser: "models.zip" in browser.get_downloadable_files())
            driver.download_file("models.zip", str(tmp_path))
            with ZipFile(tmp_path / "models.zip") as archive:
                paths = [name.split("/") for name in archive.namelist()]
                assert len(paths) == 2
                assert len({folder for folder, name in paths}) == 2
                assert {name for folder, name in paths} == {"file7.uvl", "file4.uvl"}

        driver.back()
        wait.until(EC.text_to_be_present_in_element(count, "0"))
        driver.find_element(By.ID, "search-query").clear()
        driver.find_element(By.ID, "search-query").send_keys("file4.uvl")
        wait.until(EC.text_to_be_present_in_element(explore_button, "Add to cart"))

        driver.find_element(By.ID, "search-query").clear()
        driver.find_element(By.ID, "search-query").send_keys("Sample dataset 3")
        explore_downloads = (
            By.XPATH,
            "//div[@id='results-container']//div[contains(@class,'card-body')]"
            "[.//h2/a[normalize-space()='Sample dataset 3']]//span[@title='Downloads']",
        )
        wait.until(EC.text_to_be_present_in_element(explore_downloads, str(before + 1)))
        assert int(driver.find_element(*explore_downloads).text) == before + 1

        driver.get(f"{host}/doi/10.1234/dataset3/files/file7.uvl")
        wait.until(EC.text_to_be_present_in_element(dataset_button, "Add to cart"))
        assert int(driver.find_element(*downloads).text.split()[0]) == before + 1
    finally:
        close_driver(driver)
