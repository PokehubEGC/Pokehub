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


def test_pokehub_upload_optional_github_folder_and_rejection_reasons():
    driver = initialize_driver()
    wait = WebDriverWait(driver, 15)

    try:
        host = get_host_for_selenium_testing()

        driver.get(f"{host}/login")
        email_field = wait.until(EC.presence_of_element_located((By.NAME, "email")))
        password_field = driver.find_element(By.NAME, "password")
        email_field.clear()
        email_field.send_keys("user1@example.com")
        password_field.clear()
        password_field.send_keys("1234")
        password_field.send_keys(Keys.RETURN)
        wait.until(lambda d: "/login" not in d.current_url)

        driver.get(f"{host}/pokehub/upload")
        wait.until(EC.presence_of_element_located((By.ID, "stepper_upload_dataset")))

        # 1. Verify GitHub folder field is optional
        github_path = driver.find_element(By.ID, "github_path")
        assert github_path.get_attribute("required") is None

        # 2. Intercept /hubfile/import-github to test empty-folder payload and UI rejection rendering
        driver.execute_script("""
            window.__lastGithubPayload = null;
            const origFetch = window.fetch;
            window.fetch = async (url, opts) => {
                if (typeof url === 'string' && url.includes('/hubfile/import-github')) {
                    window.__lastGithubPayload = JSON.parse(opts.body);
                    return new Response(JSON.stringify({
                        imported: [{ filename: 'ou_team.json', relative_path: 'teams/ou_team.json' }],
                        rejected: [{ filename: 'broken_team.json', reason: 'Missing required field: equipo' }],
                        skipped: []
                    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
                }
                return origFetch(url, opts);
            };

            const pathInput = document.getElementById('github_path');
            pathInput.value = '';
            const cardBody = pathInput.closest('.card-body') || pathInput.parentElement.parentElement.parentElement;
            const urlInput = cardBody.querySelector('input[type="text"], input[type="url"]');
            if (urlInput && urlInput !== pathInput) {
                urlInput.value = 'https://github.com/PokehubEGC/Pokehub';
                urlInput.dispatchEvent(new Event('input', { bubbles: true }));
            }
            """)

        import_btn = driver.find_element(By.XPATH, "//button[contains(normalize-space(), 'Import from GitHub')]")
        driver.execute_script("arguments[0].click();", import_btn)

        # 3. Verify request sent empty/null folder and UI renders breakdown/status
        wait.until(lambda d: d.execute_script("return window.__lastGithubPayload !== null;"))
        sent_payload = driver.execute_script("return window.__lastGithubPayload;")
        assert not sent_payload.get("folder")

        wait.until(
            lambda d: (
                d.find_element(By.ID, "github_import_breakdown").get_attribute("textContent").strip() != ""
                or d.find_element(By.ID, "github_upload_status").get_attribute("textContent").strip() != ""
            )
        )
        breakdown_text = driver.find_element(By.ID, "github_import_breakdown").get_attribute("textContent")
        status_text = driver.find_element(By.ID, "github_upload_status").get_attribute("textContent")
        combined_text = f"{status_text}\n{breakdown_text}"
        assert "broken_team.json" in combined_text or "rejected" in combined_text.lower()
    finally:
        close_driver(driver)
