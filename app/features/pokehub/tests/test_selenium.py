import pytest
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from app.environment.host import get_host_for_selenium_testing
from app.selenium.common import close_driver, initialize_driver

pytestmark = pytest.mark.e2e


def test_pokehub_upload_page():
    driver = initialize_driver()
    wait = WebDriverWait(driver, 15)

    try:
        host = get_host_for_selenium_testing()

        # Log in with seeded user1 so /pokehub/upload is accessible
        driver.get(f"{host}/login")
        email_field = wait.until(EC.presence_of_element_located((By.NAME, "email")))
        password_field = driver.find_element(By.NAME, "password")
        email_field.clear()
        email_field.send_keys("user1@example.com")
        password_field.clear()
        password_field.send_keys("1234")
        password_field.send_keys(Keys.RETURN)
        wait.until(lambda d: "/login" not in d.current_url)

        # Open Pokéhub upload page
        driver.get(f"{host}/pokehub/upload")
        stepper = wait.until(EC.presence_of_element_located((By.ID, "stepper_upload_dataset")))

        # Verify Pokéhub terminology (no residual UVL labels)
        stepper_text = stepper.text
        assert "Upload Pokéhub JSON files" in stepper_text
        assert "Upload UVL files" not in stepper_text

        dropzone = driver.find_element(By.ID, "uvl_dropzone")
        assert dropzone.get_attribute("data-accepted-files") == ".json,.zip"
        assert dropzone.get_attribute("data-dataset-kind") == "pokehub"

        github_path = driver.find_element(By.ID, "github_path")
        placeholder = github_path.get_attribute("placeholder") or ""
        assert ".json" in placeholder
        assert ".uvl" not in placeholder
    finally:
        close_driver(driver)
