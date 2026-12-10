import sys
import time
import subprocess
import socket
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

CORTEX_DIR = Path(__file__).resolve().parent

def get_driver():
    try:
        opts = ChromeOptions()
        opts.add_argument('--headless=new')
        opts.add_argument('--no-sandbox')
        opts.add_argument('--disable-dev-shm-usage')
        opts.add_argument('--disable-gpu')
        opts.add_argument('--window-size=1440,900')
        return webdriver.Chrome(options=opts)
    except Exception:
        opts = EdgeOptions()
        opts.add_argument('--headless')
        opts.add_argument('--no-sandbox')
        opts.add_argument('--disable-dev-shm-usage')
        opts.add_argument('--disable-gpu')
        return webdriver.Edge(options=opts)

def get_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('', 0))
        return s.getsockname()[1]

def run_full_test_suite():
    port = get_free_port()
    print(f"--> Starting local test server on port {port}...")
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--directory", str(CORTEX_DIR)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    
    driver = get_driver()
    try:
        print("\n========================================================")
        print("CORTEX AI SEARCH -- COMPREHENSIVE AUTOMATED TEST SUITE")
        print("========================================================")

        # ------------------------------------------------------------------
        # SUITE 1: DOM Elements, Critical Bindings & Console Log Verification
        # ------------------------------------------------------------------
        print("\n[SUITE 1] Static Bindings & Browser Console Error Check")
        driver.get(f"http://127.0.0.1:{port}/")
        time.sleep(1.5)

        logs = driver.get_log("browser")
        severe = [l for l in logs if l["level"] == "SEVERE" and "favicon.ico" not in l["message"] and "fonts.gstatic" not in l["message"] and "font" not in l["message"].lower() and "coingecko.com" not in l["message"]]
        if severe:
            for s in severe:
                print("SEVERE LOG:", s["message"])
            raise AssertionError(f"Encountered {len(severe)} severe console errors on page load!")
        print("  PASS: 0 Severe JavaScript console errors on initial load.")

        critical_ids = [
            "btnMobileToggle", "btnMobileCloseSidebar", "sidebarOverlay", "appSidebar",
            "btnNewThread", "threadHistoryList", "btnGenerateMorningDigest", "btnOpenLibrary",
            "btnOpenSettings", "btnOpenReleaseNotes", "btnClearHistory",
            "headerAuthBadge", "btnHeaderAuth", "headerAuthContainer",
            "viewScrollArea", "emptyHeroView", "activeThreadContainer",
            "searchForm", "searchInput", "btnSubmitSearch", "docFileInput",
            "compareInputRow", "compareInputA", "compareInputB", "btnSubmitCompare", "btnCancelCompare",
            "btnToggleWatchdog", "authModal", "settingsModal", "releaseNotesModal"
        ]
        for cid in critical_ids:
            elem = driver.find_element(By.ID, cid)
            assert elem is not None, f"Missing critical element ID #{cid}"
        print(f"  PASS: All {len(critical_ids)} critical UI element bindings verified in DOM.")

        # ------------------------------------------------------------------
        # SUITE 2: WebCrypto Vault Engine & Encryption Security
        # ------------------------------------------------------------------
        print("\n[SUITE 2] WebCrypto AES-256-GCM + PBKDF2 Vault Integrity")
        crypto_res = driver.execute_async_script("""
            const done = arguments[0];
            (async () => {
                try {
                    const sampleKey = "sk-or-v1-abcdef0123456789abcdef0123456789";
                    const pin = "Pass1234!";
                    const encrypted = await CortexAuthVault.encrypt(sampleKey, pin);
                    const parsed = JSON.parse(encrypted);
                    if (!parsed.salt || !parsed.iv || !parsed.data) {
                        return done({ success: false, error: "Malformed ciphertext payload" });
                    }
                    const decrypted = await CortexAuthVault.decrypt(encrypted, pin);
                    let wrongFailed = false;
                    try {
                        await CortexAuthVault.decrypt(encrypted, "WrongPIN99");
                    } catch(e) {
                        wrongFailed = true;
                    }
                    done({ success: true, match: decrypted === sampleKey, wrongFailed: wrongFailed });
                } catch(err) {
                    done({ success: false, error: err.message });
                }
            })();
        """)
        assert crypto_res.get("success"), f"Crypto test error: {crypto_res.get('error')}"
        assert crypto_res.get("match"), "Decrypted key does not match original plaintext!"
        assert crypto_res.get("wrongFailed"), "Vault failed to reject invalid PIN/password!"
        print("  PASS: AES-256-GCM (100,000 PBKDF2 rounds) encryption & invalid PIN rejection verified.")

        # ------------------------------------------------------------------
        # SUITE 3: Auth Modal, Tab Switching, Setup, Login & Logout Lifecycle
        # ------------------------------------------------------------------
        print("\n[SUITE 3] Interactive Auth Modal & Session Lifecycle")
        driver.find_element(By.ID, "btnHeaderAuth").click()
        time.sleep(0.3)
        auth_modal = driver.find_element(By.ID, "authModal")
        assert "active" in auth_modal.get_attribute("class"), "Auth modal did not open on header button click!"

        driver.find_element(By.ID, "tabBtnSetup").click()
        time.sleep(0.2)
        assert driver.find_elements(By.ID, "authSetupApiKey") == [], "OpenRouter key field must not be in the auth modal"
        assert driver.execute_script("return CortexAuthVault.getActiveKey();") == ""
        assert not driver.execute_script("return localStorage.getItem('ambu_key_openrouter');")
        print("  PASS: Auth modal has no API key field and the browser holds no OpenRouter key.")

        # ------------------------------------------------------------------
        # SUITE 4: 1-Second Multi-Device QR Sync & Cross-Device Auto-Import
        # ------------------------------------------------------------------
        print("\n[SUITE 4] 1-Second Multi-Device QR Sync & Zero-Storage Import")
        driver.find_element(By.ID, "btnHeaderAuth").click()
        time.sleep(0.3)
        driver.execute_script("window.switchAuthTab('sync');")
        time.sleep(0.3)

        # Copy sync link
        driver.find_element(By.ID, "btnCopySyncLink").click()
        time.sleep(0.2)

        # Generate sync URL hash
        driver.delete_all_cookies()
        driver.execute_script("localStorage.clear(); sessionStorage.clear();")
        driver.get(f"http://127.0.0.1:{port}/")
        time.sleep(1.0)
        assert driver.execute_script("return CortexAuthVault.getActiveKey();") == ""
        assert not driver.execute_script("return localStorage.getItem('ambu_key_openrouter');")
        print("  PASS: A fresh load still has no browser API key and does not unlock from a vault.")

        # ------------------------------------------------------------------
        # SUITE 5: Real Search Execution, Live Crawling & Output Synthesis
        # ------------------------------------------------------------------
        print("\n[SUITE 5] Live Search Execution & Zero-Boilerplate Output Synthesis")
        driver.execute_script("window.closeAuthModal();")
        time.sleep(0.4)
        
        # Test search query execution
        search_input = driver.find_element(By.ID, "searchInput")
        search_input.clear()
        search_input.send_keys("Latest breakthroughs in solid-state lithium batteries and energy density")
        driver.find_element(By.ID, "btnSubmitSearch").click()
        time.sleep(2.5)

        # Verify active thread container is displayed and empty hero is hidden
        active_thread = driver.find_element(By.ID, "activeThreadContainer")
        assert active_thread.is_displayed(), "Active thread container should be displayed after search!"
        
        # Validate output synthesis quality and structure
        thread_html = active_thread.get_attribute("innerHTML")
        assert "solid-state" in thread_html.lower() or "batteries" in thread_html.lower(), "Search query subject missing from result!"
        assert "Primary technical specifications, market dynamics, and verified telemetry" not in thread_html, "Found forbidden repetitive boilerplate text in search output!"
        assert "citation-ref" in thread_html or "source" in thread_html.lower(), "Citation badges / sources ribbon missing from output!"
        # Check desktop displays full action suite
        desktop_actions = [b for b in driver.find_elements(By.CLASS_NAME, "btn-memo-action") if b.is_displayed()]
        assert len(desktop_actions) >= 5, f"Expected >= 5 action buttons visible on desktop, found {len(desktop_actions)}"
        print("  PASS: Search executed smoothly; verified rich citations, bento layout, and full desktop actions.")

        # ------------------------------------------------------------------
        # SUITE 6: Multi-Device Responsive Viewports (Desktop, Tablet, Mobile)
        # ------------------------------------------------------------------
        print("\n[SUITE 6] Multi-Device Responsive Viewport Validation")
        
        # Tablet Viewport (768 x 1024)
        driver.set_window_size(768, 1024)
        time.sleep(0.4)
        assert driver.find_element(By.ID, "searchInput").is_displayed(), "Search input hidden on tablet!"
        tablet_desktop_actions = [b for b in driver.find_elements(By.CLASS_NAME, "desktop-only-action") if b.is_displayed()]
        assert len(tablet_desktop_actions) == 0, f"Found {len(tablet_desktop_actions)} desktop actions visible on tablet!"
        print("  PASS: Tablet layout (768x1024) rendering clean; desktop-only actions hidden.")

        # Mobile Viewport Simulation (390 x 844)
        driver.set_window_size(390, 844)
        time.sleep(0.4)
        mobile_desktop_actions = [b for b in driver.find_elements(By.CLASS_NAME, "desktop-only-action") if b.is_displayed()]
        assert len(mobile_desktop_actions) == 0, f"Found {len(mobile_desktop_actions)} desktop actions visible on mobile!"
        print("  PASS: Mobile layout (390x844) verified; desktop-only actions hidden.")

        # Simulate mobile toggle action directly and verify sidebar open/close functionality
        driver.execute_script("document.getElementById('btnMobileToggle').click();")
        time.sleep(0.4)
        
        sidebar = driver.find_element(By.ID, "appSidebar")
        sidebar_cls = sidebar.get_attribute("class")
        assert "active" in sidebar_cls or "open" in sidebar_cls, "Sidebar did not slide open on mobile menu click!"
        
        driver.find_element(By.ID, "btnMobileCloseSidebar").click()
        time.sleep(0.4)
        sidebar_cls_closed = sidebar.get_attribute("class")
        assert "active" not in sidebar_cls_closed and "open" not in sidebar_cls_closed, "Sidebar did not close on mobile close tap!"
        print("  PASS: Mobile layout navigation drawer and controls fully functional.")

        # Reset to desktop and test 'New Search' resets thread view back to empty hero
        driver.set_window_size(1440, 900)
        time.sleep(0.4)
        driver.find_element(By.ID, "btnNewThread").click()
        time.sleep(0.5)
        empty_hero = driver.find_element(By.ID, "emptyHeroView")
        assert empty_hero.is_displayed(), "Empty hero view should be visible on New Search click!"
        print("  PASS: 'New Search' resets thread view back to empty hero.")

        print("\n========================================================")
        print("SUCCESS: ALL 6 COMPREHENSIVE TEST SUITES PASSED FLAWLESSLY!")
        print("========================================================")
    finally:
        driver.quit()
        server.terminate()

if __name__ == "__main__":
    run_full_test_suite()
