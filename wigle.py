import os
import csv
import time
import requests
from dotenv import load_dotenv

# This script is responsible for collecting Wi-Fi network
# geolocation data from the WiGLE API and saving it to a CSV file.

# Config
load_dotenv()
WIGLE_USER = os.getenv("WIGLE_USER")
WIGLE_API_KEY = os.getenv("WIGLE_API_KEY")

# Geographic coordinates (area around the Sorbonne, Paris)
LAT_MIN = 48.844782
LAT_MAX = 48.849412
LON_MIN = 2.356951
LON_MAX = 2.356555
MIN_LASTUPDT = "20230101000000"

# Output file name
OUTPUT_CSV = 'paris_2023.csv'

# Query Wigle's API
def search_wigle(lat1, lat2, lon1, lon2, search_after=None):
    url = "https://api.wigle.net/api/v2/network/search"
    params = {
        "latrange1": lat1,
        "latrange2": lat2,
        "longrange1": lon1,
        "longrange2": lon2,
        "lastupdt": MIN_LASTUPDT,
        "type": "WIFI",
    }
    if search_after:
        params["searchAfter"] = search_after  # Pagination

    response = requests.get(
        url,
        auth=(WIGLE_USER, WIGLE_API_KEY),
        params=params
    )

    if response.status_code == 200:
        return response.json()
    else:
        print("Error:", response.status_code, response.text)
        return None

def main():
    print("Starting data collection from WiGLE...")
    all_results = []
    search_after = None
    pages = 0
    last_search_after = None  # used to detect a stuck loop

    while True:
        data = search_wigle(LAT_MIN, LAT_MAX, LON_MIN, LON_MAX, search_after)

        # API error or success == False
        if not data or not data.get("success"):
            print("Arrêt: réponse invalide ou 'success' == False.")
            break

        results = data.get("results", [])
        print(f"Page {pages + 1} : {len(results)} résultats récupérés")

        # if no more results were returned, stop
        if not results:
            print("Arrêt: plus aucun résultat.")
            break

        all_results.extend(results)
        pages += 1

        # prepare next page
        new_search_after = data.get("searchAfter")

        # if searchAfter is missing, pagination is over
        if not new_search_after:
            print("Arrêt: pas de 'searchAfter' pour la page suivante.")
            break

        # failsafe: if searchAfter does not change, something is wrong → stop
        if new_search_after == last_search_after:
            print("Arrêt: 'searchAfter' inchangé, on évite une boucle infinie.")
            break

        last_search_after = new_search_after
        search_after = new_search_after

        # respect API usage limits
        time.sleep(1)

    # Save data to .csv file
    with open(OUTPUT_CSV, "w", newline='', encoding='utf-8') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow([
            "Nom du réseau (SSID)",
            "Adresse MAC (BSSID)",
            "Latitude",
            "Longitude",
            "Dernière détection"
        ])

        for r in all_results:
            writer.writerow([
                r.get("ssid", ""),
                r.get("netid", ""),
                r.get("trilat", ""),
                r.get("trilong", ""),
                r.get("channel", ""),
                r.get("encryption", ""),
                r.get("lastupdt", "")
            ])

    print(f"\n Data saved to: {OUTPUT_CSV} ({len(all_results)} rows)")

if __name__ == "__main__":
    main()
