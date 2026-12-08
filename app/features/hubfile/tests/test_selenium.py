import tempfile
import time
from pathlib import Path

import pytest
from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from app.environment.host import get_host_for_selenium_testing
from app.selenium.common import close_driver, initialize_driver

pytestmark = pytest.mark.e2e

# Seeded dataset 1 (see app/features/dataset/seeders.py) always has file1.uvl,
# so tests can navigate straight to a page with a model selected.
DATASET_WITH_MODEL_URL = "/doi/10.1234/dataset1/files/file1.uvl"


def test_hubfile_index():

    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()

        # Open the index page
        driver.get(f"{host}/hubfile")

        # Wait a little while to make sure the page has loaded completely
        time.sleep(4)

        try:

            pass

        except NoSuchElementException:
            raise AssertionError("Test failed!")

    finally:

        # Close the browser
        close_driver(driver)


# ---------- LaTeX Export UI Tests ----------


def test_latex_export_button_visible_in_workbench():
    """Verify that the LaTeX export button appears in the workbench."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        # Navigate to a dataset with models (adjust URL as needed)
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        # Find the LaTeX export button
        latex_btn = driver.find_element(By.ID, "workbench-export-latex")
        assert latex_btn is not None
        assert latex_btn.is_displayed()

    except NoSuchElementException:
        raise AssertionError("LaTeX export button not found!")

    finally:
        close_driver(driver)


def test_latex_export_modal_opens_on_button_click():
    """Verify that clicking the LaTeX button opens the modal."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        # Click the LaTeX export button
        latex_btn = driver.find_element(By.ID, "workbench-export-latex")
        latex_btn.click()

        time.sleep(2)

        # Wait for modal to appear
        modal = WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "latexExportModal")))

        assert modal.is_displayed()

    except NoSuchElementException:
        raise AssertionError("Modal did not appear!")

    finally:
        close_driver(driver)


def test_latex_export_modal_contains_correct_text():
    """Verify that the modal contains the expected content."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        # Click the LaTeX export button
        latex_btn = driver.find_element(By.ID, "workbench-export-latex")
        latex_btn.click()

        time.sleep(2)

        # Wait for modal and check content
        modal = WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "latexExportModal")))

        modal_text = modal.text
        assert "Choose how you want to export your LaTeX file" in modal_text
        assert ".tex" in modal_text
        assert "uvlhighlight" in modal_text

    except (NoSuchElementException, AssertionError) as e:
        raise AssertionError(f"Modal content verification failed: {e}")

    finally:
        close_driver(driver)


def test_latex_export_modal_download_button_works():
    """Verify that the 'Download ZIP' option in the modal is present and clickable."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        # Click the LaTeX export button
        latex_btn = driver.find_element(By.ID, "workbench-export-latex")
        latex_btn.click()

        time.sleep(2)

        # Wait for modal
        WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "latexExportModal")))

        # Check the "Download ZIP" option
        download_option = driver.find_element(By.ID, "latexExportDownloadOption")
        assert "Download ZIP" in download_option.text
        assert download_option.is_enabled()

    except (NoSuchElementException, AssertionError) as e:
        raise AssertionError(f"Download option verification failed: {e}")

    finally:
        close_driver(driver)


def test_latex_export_modal_closes_with_close_button():
    """Verify that clicking the Close button closes the modal."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        # Click the LaTeX export button to open modal
        latex_btn = driver.find_element(By.ID, "workbench-export-latex")
        latex_btn.click()

        time.sleep(2)

        # Wait for modal to be visible
        modal = WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "latexExportModal")))
        assert modal.is_displayed()

        # Click the Close button
        close_btn = driver.find_element(By.XPATH, "//*[@id='latexExportModal']//button[contains(text(), 'Close')]")
        close_btn.click()

        time.sleep(1)

        # Verify modal is hidden
        WebDriverWait(driver, 10).until(EC.invisibility_of_element_located((By.ID, "latexExportModal")))

    except (NoSuchElementException, AssertionError) as e:
        raise AssertionError(f"Modal close verification failed: {e}")

    finally:
        close_driver(driver)


def test_latex_export_modal_header_text():
    """Verify that the modal header displays correct title."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        # Click the LaTeX export button
        latex_btn = driver.find_element(By.ID, "workbench-export-latex")
        latex_btn.click()

        time.sleep(2)

        # Wait for modal
        modal_title = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "latexExportModalLabel")))

        assert modal_title.text == "Export to LaTeX"

    except (NoSuchElementException, AssertionError) as e:
        raise AssertionError(f"Modal title verification failed: {e}")

    finally:
        close_driver(driver)


def test_latex_export_button_has_tooltip():
    """Verify that the LaTeX export button has a tooltip."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        # Find the LaTeX button
        latex_btn = driver.find_element(By.ID, "workbench-export-latex")

        # Bootstrap's tooltip JS moves the original `title` into
        # `data-bs-original-title` once it initializes, to stop the native
        # browser tooltip from showing alongside its own. Check both.
        tooltip_title = latex_btn.get_attribute("title") or latex_btn.get_attribute("data-bs-original-title")
        assert tooltip_title == "Export to LaTeX", f"Expected 'Export to LaTeX', got: {tooltip_title}"

        # Optionally, check for data-bs-toggle tooltip
        tooltip_toggle = latex_btn.get_attribute("data-bs-toggle")
        assert tooltip_toggle == "tooltip", f"Expected 'tooltip', got: {tooltip_toggle}"

    except (NoSuchElementException, AssertionError) as e:
        raise AssertionError(f"Tooltip verification failed: {e}")

    finally:
        close_driver(driver)


def test_latex_export_modal_can_be_opened_multiple_times():
    """Verify that the modal can be opened, closed, and opened again."""
    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()
        driver.get(f"{host}{DATASET_WITH_MODEL_URL}")

        time.sleep(3)

        latex_btn = driver.find_element(By.ID, "workbench-export-latex")

        # First open
        latex_btn.click()
        time.sleep(1)
        modal = WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "latexExportModal")))
        assert modal.is_displayed()

        # Close
        close_btn = driver.find_element(By.XPATH, "//*[@id='latexExportModal']//button[contains(text(), 'Close')]")
        close_btn.click()
        time.sleep(1)

        # Verify closed
        WebDriverWait(driver, 10).until(EC.invisibility_of_element_located((By.ID, "latexExportModal")))

        # Second open (reusability test)
        latex_btn.click()
        time.sleep(1)
        modal = WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "latexExportModal")))
        assert modal.is_displayed()

    except (NoSuchElementException, AssertionError) as e:
        raise AssertionError(f"Modal reusability test failed: {e}")

    finally:
        close_driver(driver)


# ---------- Multiformat Dropzone & GitHub Import UI Tests ----------


def _login_as_user1(driver, wait, host):
    driver.get(f"{host}/login")
    email_field = wait.until(EC.presence_of_element_located((By.NAME, "email")))
    password_field = driver.find_element(By.NAME, "password")
    email_field.clear()
    email_field.send_keys("user1@example.com")
    password_field.clear()
    password_field.send_keys("1234")
    password_field.send_keys(Keys.RETURN)
    wait.until(lambda d: "/login" not in d.current_url)


def _open_step2_upload(driver, wait, host, path="/datasets/upload"):
    driver.get(f"{host}{path}")
    wait.until(EC.presence_of_element_located((By.ID, "stepper_upload_dataset")))

    title_inputs = driver.find_elements(By.NAME, "title")
    if title_inputs and title_inputs[0].is_displayed() and not title_inputs[0].get_attribute("value"):
        title_inputs[0].send_keys("Selenium Multiformat Test Dataset")

    continue_btn = wait.until(EC.element_to_be_clickable((By.ID, "continue_button")))
    continue_btn.click()


def test_dropzone_multiformat_and_file_rejection_breakdown():
    """Verify multiformat Dropzone configuration and UI breakdown on rejected files."""
    driver = initialize_driver()
    wait = WebDriverWait(driver, 15)

    try:
        host = get_host_for_selenium_testing()
        _login_as_user1(driver, wait, host)
        _open_step2_upload(driver, wait, host, "/datasets/upload")

        dropzone = wait.until(EC.presence_of_element_located((By.ID, "uvl_dropzone")))
        accepted = dropzone.get_attribute("data-accepted-files") or ""
        assert ".uvl" in accepted
        assert ".zip" in accepted

        with tempfile.TemporaryDirectory() as tmpdir:
            bad_uvl = Path(tmpdir) / "invalid_syntax.uvl"
            bad_uvl.write_text("not a valid uvl file {{{", encoding="utf-8")

            file_input = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input.dz-hidden-input")))
            file_input.send_keys(str(bad_uvl))

            wait.until(lambda d: "invalid_syntax.uvl" in d.find_element(By.ID, "stepper_upload_dataset").text)
            step_text = driver.find_element(By.ID, "stepper_upload_dataset").text
            assert "invalid_syntax.uvl" in step_text
    finally:
        close_driver(driver)


def test_github_import_form_and_detailed_breakdown_in_ui():
    """Verify GitHub import form fields and rendered breakdown of imported/rejected files."""
    driver = initialize_driver()
    wait = WebDriverWait(driver, 15)

    try:
        host = get_host_for_selenium_testing()
        _login_as_user1(driver, wait, host)
        _open_step2_upload(driver, wait, host, "/datasets/upload")

        repo_input = wait.until(EC.visibility_of_element_located((By.ID, "github_repo_url")))
        branch_input = driver.find_element(By.ID, "github_branch")
        path_input = driver.find_element(By.ID, "github_path")

        assert branch_input.get_attribute("value") == "main"

        repo_input.clear()
        repo_input.send_keys("https://github.com/example/uvl-models")
        branch_input.clear()
        branch_input.send_keys("dev")
        path_input.clear()
        path_input.send_keys("models/")

        driver.execute_script("""
            window.__originalFetch = window.fetch;
            window.fetch = function(url, options) {
                if (typeof url === 'string' && url.includes('/hubfile/list-github-files')) {
                    return Promise.resolve(new Response(JSON.stringify({
                        files: ['valid_model.uvl', 'broken_model.uvl']
                    }), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' }
                    }));
                }
                if (typeof url === 'string' && url.includes('/hubfile/upload-github')) {
                    const payload = options && options.body ? JSON.parse(options.body) : {};
                    if (payload.file_path && payload.file_path.includes('broken_model.uvl')) {
                        return Promise.resolve(new Response(JSON.stringify({
                            message: 'Invalid UVL syntax at line 3'
                        }), {
                            status: 400,
                            headers: { 'Content-Type': 'application/json' }
                        }));
                    }
                    return Promise.resolve(new Response(JSON.stringify({
                        filename: 'temp_valid_model.uvl'
                    }), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' }
                    }));
                }
                return window.__originalFetch.apply(this, arguments);
            };
            """)

        wait.until(EC.element_to_be_clickable((By.ID, "github_upload_btn"))).click()
        file_list = wait.until(EC.visibility_of_element_located((By.ID, "github_file_list_container")))
        assert "valid_model.uvl" in file_list.text
        assert "broken_model.uvl" in file_list.text

        wait.until(EC.element_to_be_clickable((By.ID, "github_upload_btn"))).click()

        fast_wait = WebDriverWait(driver, 5, poll_frequency=0.1)
        status_box = fast_wait.until(
            lambda d: (
                d.find_element(By.ID, "github_upload_status")
                if "Downloaded 1 file(s) successfully" in d.find_element(By.ID, "github_upload_status").text
                else False
            )
        )
        assert "Failed: 1" in status_box.text
        fast_wait.until(lambda d: "valid_model.uvl" in d.find_element(By.TAG_NAME, "body").text)
    finally:
        close_driver(driver)
