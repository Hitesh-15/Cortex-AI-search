import http.server, threading, time
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory='.', **kwargs)
    def log_message(self, format, *args):
        pass

class ThreadedHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

server = ThreadedHTTPServer(('127.0.0.1', 0), Handler)
port = server.server_address[1]
t = threading.Thread(target=server.serve_forever, daemon=True)
t.start()

opts = Options()
opts.page_load_strategy = 'eager'
opts.add_argument('--headless=new')
opts.add_argument('--no-sandbox')
driver = webdriver.Chrome(options=opts)
driver.set_window_size(1366, 768)

try:
    driver.get(f'http://127.0.0.1:{port}/index.html')
    time.sleep(1.0)

    print("=== TESTING ALL SIDEBAR DESKS, BUTTONS & ACTIONS ===")

    desks = [
        ('finance', 'Financial Markets Intelligence', None),  # dynamically populated by live market RSS or fallback cards
        ('academic', 'Academic & Frontier Research', None),
        ('code', 'Engineering & Code Solutions', None),
        ('writing', 'Executive Strategy & Memos', None),
        ('web', 'Where knowledge begins', None)
    ]

    for mode, exp_title, exp_card in desks:
        el = driver.find_element(By.XPATH, f"//div[contains(@class, 'focus-nav-item') and @data-mode='{mode}']")
        el.click()
        time.sleep(0.3)
        
        t_text = driver.find_element(By.ID, "heroTitle").text
        cards = driver.find_elements(By.CSS_SELECTOR, "#trendingCardsGrid .trending-card")
        first_title = cards[0].find_element(By.CLASS_NAME, "trending-card-title").text
        
        assert exp_title.lower() in t_text.lower(), f"Desk {mode}: expected title '{exp_title}', got '{t_text}'"
        if exp_card:
            assert exp_card.lower() in first_title.lower(), f"Desk {mode}: expected card '{exp_card}', got '{first_title}'"
        else:
            assert len(first_title.strip()) > 10, f"Desk {mode}: expected populated first card title, got '{first_title}'"
        assert len(cards) == 4, f"Desk {mode}: expected 4 cards, got {len(cards)}"
        assert "active" in el.get_attribute("class"), f"Desk {mode}: should have active class"
        print(f"  [PASS] Desk '{mode}' successfully selected, title: '{t_text}', first card: '{first_title}'")

    # Execute Search from Card
    cards = driver.find_elements(By.CSS_SELECTOR, "#trendingCardsGrid .trending-card")
    cards[0].click()
    time.sleep(3.0)
    assert driver.find_element(By.ID, "activeThreadContainer").is_displayed()
    print("  [PASS] Card click successfully triggers search execution!")

    # New Search Button
    btn_new = driver.find_element(By.ID, "btnNewThread")
    btn_new.click()
    time.sleep(0.4)
    assert driver.find_element(By.ID, "emptyHeroView").is_displayed()
    print("  [PASS] '+ New Search' button returns to dashboard view!")

    # Public static layout: Daily Digest button visible; Private Vault & Research Bot hidden
    assert not driver.find_element(By.ID, "btnOpenPrivateStage2").is_displayed(), "Private Vault should be hidden on public static site"
    assert not driver.find_element(By.ID, "btnOpenAutonomousBot").is_displayed(), "Research Bot should be hidden on public static site"
    btn_digest = driver.find_element(By.ID, "btnGenerateMorningDigest")
    assert btn_digest.is_displayed(), "Daily Digest should be visible on public static site"
    assert "Daily Digest" in btn_digest.text
    btn_digest.click()
    time.sleep(3.0)
    assert driver.find_element(By.ID, "activeThreadContainer").is_displayed()
    print("  [PASS] Public static layout: Daily Digest visible & triggers briefing; private/bot buttons hidden!")

    # Return to dashboard and verify Private/Backend layout (Vault & Research Bot + Generate today's digest inside modal)
    btn_new.click()
    time.sleep(0.4)
    driver.execute_script("""
      const m = document.createElement('meta');
      m.name = 'cortex-backend';
      m.content = '1';
      document.head.appendChild(m);
      window.CortexPrivateAssistant = window.CortexPrivateAssistant || {};
      window.CortexPrivateAssistant.backendAvailable = true;
      if (typeof window.syncSidebarFooterForHost === 'function') window.syncSidebarFooterForHost();
    """)
    time.sleep(0.3)
    assert driver.find_element(By.ID, "btnOpenPrivateStage2").is_displayed(), "Private Vault & Advisor should be visible on backend host"
    bot_btn = driver.find_element(By.ID, "btnOpenAutonomousBot")
    assert bot_btn.is_displayed(), "Research Bot should be visible on backend host"
    assert "Research Bot" in bot_btn.text
    assert not driver.find_element(By.ID, "btnGenerateMorningDigest").is_displayed(), "Sidebar Daily Digest should be hidden on backend host"
    bot_btn.click()
    time.sleep(0.4)
    bot_digest_btn = driver.find_element(By.ID, "btnBotGenerateDigest")
    assert bot_digest_btn.is_displayed() and "Generate today's digest" in bot_digest_btn.text
    bot_digest_btn.click()
    time.sleep(3.0)
    assert driver.find_element(By.ID, "activeThreadContainer").is_displayed()
    print("  [PASS] Backend host layout: Private Vault & Research Bot visible; in-modal 'Generate today's digest' works!")

    # Return to dashboard
    btn_new.click()
    time.sleep(0.4)

    # Footer Modals
    btn_lib = driver.find_element(By.ID, "btnOpenLibrary")
    btn_lib.click()
    time.sleep(0.4)
    assert driver.find_element(By.ID, "libraryModal").is_displayed()
    driver.execute_script("closeLibraryModal();")
    time.sleep(0.4)
    print("  [PASS] Library button opens library modal!")

    btn_set = driver.find_element(By.ID, "btnOpenSettings")
    btn_set.click()
    time.sleep(0.4)
    assert driver.find_element(By.ID, "settingsModal").is_displayed()
    driver.execute_script("closeSettingsModal();")
    time.sleep(0.3)
    print("  [PASS] Settings button opens settings modal!")
    print("ALL SIDEBAR CHECKS PASSED 100%!")
finally:
    driver.quit()
    server.shutdown()
