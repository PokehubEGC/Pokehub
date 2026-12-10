import os
import re
import time
from uuid import uuid4

import pyotp
import pytest
from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from sqlalchemy import create_engine, delete, insert
from werkzeug.security import generate_password_hash

from app.config import Config
from app.environment.host import get_host_for_selenium_testing
from app.features.auth.models import User
from app.features.profile.models import UserProfile
from app.selenium.common import close_driver, initialize_driver

pytestmark = pytest.mark.e2e


def test_login_and_check_element():

    driver = initialize_driver()

    try:
        host = get_host_for_selenium_testing()

        # Open the login page
        driver.get(f"{host}/login")

        # Wait a little while to make sure the page has loaded completely
        time.sleep(4)

        # Find the username and password field and enter the values
        email_field = driver.find_element(By.NAME, "email")
        password_field = driver.find_element(By.NAME, "password")

        email_field.send_keys("user1@example.com")
        password_field.send_keys("1234")

        # Send the form
        password_field.send_keys(Keys.RETURN)

        # Wait a little while to ensure that the action has been completed
        time.sleep(4)

        try:

            driver.find_element(By.XPATH, "//a[contains(., 'Explore more datasets')]")
            print("Test passed!")

        except NoSuchElementException:
            raise AssertionError("Test failed!")

    finally:

        # Close the browser
        close_driver(driver)


# --- Recovery codes -----------------------------------------------------

PASSWORD = "recovery-e2e-password"


@pytest.fixture
def browser_account():
    # The browser uses the migrated development DB, never the pytest DB that
    # the test_client fixture drops and recreates. Do not use shared seed users.
    web_db = os.environ.get("MARIADB_DATABASE")
    test_db = os.environ.get("MARIADB_TEST_DATABASE")
    if not web_db or not test_db or web_db == test_db:
        pytest.fail("Configure separate MARIADB_DATABASE and MARIADB_TEST_DATABASE for Selenium.")
    engine = create_engine(Config.SQLALCHEMY_DATABASE_URI)
    if engine.url.database != web_db:
        engine.dispose()
        pytest.fail("The development DB URL does not match MARIADB_DATABASE.")
    email = f"recovery-e2e-{uuid4().hex}@example.com"
    user_id = None
    try:
        with engine.begin() as conn:
            result = conn.execute(
                insert(User.__table__).values(email=email, password=generate_password_hash(PASSWORD), active=True)
            )
            user_id = result.inserted_primary_key[0]
            conn.execute(insert(UserProfile.__table__).values(user_id=user_id, name="Recovery", surname="E2E"))
        yield email
    finally:
        try:
            if user_id is not None:
                with engine.begin() as conn:
                    conn.execute(delete(UserProfile.__table__).where(UserProfile.__table__.c.user_id == user_id))
                    # The migration's ON DELETE CASCADE removes the recovery rows.
                    conn.execute(delete(User.__table__).where(User.__table__.c.id == user_id))
        finally:
            engine.dispose()


def _wait(driver, locator):
    return WebDriverWait(driver, 15).until(EC.visibility_of_element_located(locator))


def _enter_code(driver, code):
    field = _wait(driver, (By.NAME, "code"))
    field.clear()
    field.send_keys(code)
    field.send_keys(Keys.RETURN)


def _login(driver, host, email):
    driver.get(f"{host}/login?next=/profile/edit")
    _wait(driver, (By.NAME, "email")).send_keys(email)
    password = _wait(driver, (By.NAME, "password"))
    password.send_keys(PASSWORD)
    password.send_keys(Keys.RETURN)


def _read_codes(driver):
    codes = _wait(driver, (By.ID, "recovery-codes")).text.splitlines()
    assert len(codes) == len(set(codes)) == 10
    assert all(re.fullmatch(r"[0-9A-F]{8}(?:-[0-9A-F]{8}){3}", code) for code in codes)
    return codes


def _expect_profile(driver):
    WebDriverWait(driver, 15).until(EC.url_contains("/profile/edit"))
    _wait(driver, (By.NAME, "name"))


def _expect_rejected(driver):
    _wait(driver, (By.XPATH, "//*[contains(text(), 'Invalid verification code')]"))
    assert "/login/2fa" in driver.current_url


def test_recovery_code_lifecycle_in_browser(browser_account):
    host = get_host_for_selenium_testing()
    driver = initialize_driver()
    try:
        _login(driver, host, browser_account)
        _expect_profile(driver)
        _wait(driver, (By.CSS_SELECTOR, "a[href='/profile/2fa/setup']")).click()
        secret = _wait(driver, (By.CSS_SELECTOR, "div.form-control.font-monospace")).text.strip()
        totp = pyotp.TOTP(secret)
        setup_code = totp.now()
        _enter_code(driver, setup_code)
        original = _read_codes(driver)
        _wait(driver, (By.LINK_TEXT, "I've saved my codes")).click()
        _expect_profile(driver)
        driver.get(f"{host}/profile/2fa/recovery-codes")
        assert not driver.find_elements(By.ID, "recovery-codes")
        assert all(code not in driver.page_source for code in original)

        driver.get(f"{host}/logout")
        _login(driver, host, browser_account)
        WebDriverWait(driver, 15).until(EC.url_contains("/login/2fa"))
        assert "recovery code" in driver.page_source
        _enter_code(driver, original[0])
        _expect_profile(driver)

        driver.get(f"{host}/logout")
        _login(driver, host, browser_account)
        WebDriverWait(driver, 15).until(EC.url_contains("/login/2fa"))
        _enter_code(driver, original[0])
        _expect_rejected(driver)
        _enter_code(driver, original[1])
        _expect_profile(driver)

        # Regenerate with a fresh TOTP. Wait for the setup code's step to pass
        # rather than relying on arbitrary sleeps or sending a replayed TOTP.
        _wait(driver, (By.CSS_SELECTOR, "a[href='/profile/2fa/recovery-codes']")).click()

        def fresh_code(_):
            code = totp.now()
            return code if code != setup_code else False

        fresh = WebDriverWait(driver, 40).until(fresh_code)
        _enter_code(driver, fresh)
        new = _read_codes(driver)
        assert set(new).isdisjoint(original)
        _wait(driver, (By.LINK_TEXT, "I've saved my codes")).click()
        _expect_profile(driver)

        driver.get(f"{host}/logout")
        _login(driver, host, browser_account)
        WebDriverWait(driver, 15).until(EC.url_contains("/login/2fa"))
        _enter_code(driver, original[2])
        _expect_rejected(driver)
        _enter_code(driver, new[0])
        _expect_profile(driver)
    finally:
        close_driver(driver)
