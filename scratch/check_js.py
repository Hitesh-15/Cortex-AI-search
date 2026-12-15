import sys
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.edge.options import Options as EdgeOptions

def check():
    opts = EdgeOptions()
    opts.add_argument('--headless')
    opts.add_argument('--no-sandbox')
    opts.add_argument('--disable-dev-shm-usage')
    driver = webdriver.Edge(options=opts)
    
    html_file = Path(__file__).resolve().parent.parent / "index.html"
    driver.get(html_file.as_uri())
    
    logs = driver.get_log("browser")
    driver.quit()
    
    errors = [l for l in logs if l['level'] == 'SEVERE' and 'favicon.ico' not in l['message'] and 'fonts.gstatic.com' not in l['message'] and 'manifest.json' not in l['message'] and 'coingecko.com' not in l['message']]
    if errors:
        print("FOUND SEVERE BROWSER LOGS:")
        for e in errors:
            print(e['message'])
        sys.exit(1)
    else:
        print("SUCCESS: 0 browser syntax or runtime errors on index.html + app.js!")

if __name__ == "__main__":
    check()
