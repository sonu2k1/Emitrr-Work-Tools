import time
import base64
import requests
from urllib.parse import quote_plus

# Popular US Metro core downtown areas
TOP_US_METROS = [
    "New York, NY",
    "Los Angeles, CA",
    "Chicago, IL",
    "Houston, TX",
    "Phoenix, AZ",
    "Philadelphia, PA",
    "San Antonio, TX",
    "San Diego, CA",
    "Dallas, TX",
    "Austin, TX",
    "Miami, FL",
    "Atlanta, GA",
    "Denver, CO",
    "Seattle, WA",
    "Boston, MA",
    "Tampa, FL",
    "Charlotte, NC",
    "Nashville, TN",
    "Indianapolis, IN",
    "Columbus, OH"
]

# The 20 Major US Metro Areas expanded into key healthcare hubs & surrounding suburbs
# to provide complete metropolitan coverage (yielding 10,000+ potential practice records)
TOP_20_METROS_DEEP_HUBS = [
    # 1. New York Metro
    "New York, NY", "Brooklyn, NY", "Queens, NY", "Bronx, NY", "Jersey City, NJ", "White Plains, NY",
    # 2. Los Angeles Metro
    "Los Angeles, CA", "Long Beach, CA", "Pasadena, CA", "Anaheim, CA", "Irvine, CA", "Glendale, CA",
    # 3. Chicago Metro
    "Chicago, IL", "Naperville, IL", "Evanston, IL", "Schaumburg, IL", "Joliet, IL",
    # 4. Houston Metro
    "Houston, TX", "The Woodlands, TX", "Katy, TX", "Sugar Land, TX", "Pearland, TX",
    # 5. Phoenix Metro
    "Phoenix, AZ", "Scottsdale, AZ", "Mesa, AZ", "Chandler, AZ", "Gilbert, AZ",
    # 6. Philadelphia Metro
    "Philadelphia, PA", "Cherry Hill, NJ", "King of Prussia, PA", "Upper Darby, PA", "Wilmington, DE",
    # 7. San Antonio Metro
    "San Antonio, TX", "New Braunfels, TX", "Schertz, TX", "Boerne, TX",
    # 8. San Diego Metro
    "San Diego, CA", "Chula Vista, CA", "Carlsbad, CA", "Oceanside, CA", "La Jolla, CA",
    # 9. Dallas-Fort Worth Metro
    "Dallas, TX", "Fort Worth, TX", "Arlington, TX", "Plano, TX", "Irving, TX", "Frisco, TX",
    # 10. Austin Metro
    "Austin, TX", "Round Rock, TX", "Cedar Park, TX", "Georgetown, TX", "San Marcos, TX",
    # 11. Miami-Fort Lauderdale Metro
    "Miami, FL", "Fort Lauderdale, FL", "Boca Raton, FL", "Coral Gables, FL", "West Palm Beach, FL",
    # 12. Atlanta Metro
    "Atlanta, GA", "Alpharetta, GA", "Marietta, GA", "Sandy Springs, GA", "Roswell, GA",
    # 13. Denver Metro
    "Denver, CO", "Aurora, CO", "Lakewood, CO", "Boulder, CO", "Centennial, CO",
    # 14. Seattle Metro
    "Seattle, WA", "Bellevue, WA", "Tacoma, WA", "Redmond, WA", "Kirkland, WA",
    # 15. Boston Metro
    "Boston, MA", "Cambridge, MA", "Quincy, MA", "Newton, MA", "Somerville, MA",
    # 16. Tampa Bay Metro
    "Tampa, FL", "St. Petersburg, FL", "Clearwater, FL", "Brandon, FL", "Sarasota, FL",
    # 17. Charlotte Metro
    "Charlotte, NC", "Concord, NC", "Gastonia, NC", "Huntersville, NC", "Rock Hill, SC",
    # 18. Nashville Metro
    "Nashville, TN", "Franklin, TN", "Murfreesboro, TN", "Brentwood, TN", "Hendersonville, TN",
    # 19. Indianapolis Metro
    "Indianapolis, IN", "Carmel, IN", "Fishers, IN", "Noblesville, IN", "Greenwood, IN",
    # 20. Columbus Metro
    "Columbus, OH", "Dublin, OH", "Westerville, OH", "Grove City, OH", "Reynoldsburg, OH"
]

def geocode_location(address: str) -> dict:
    """
    Uses valentin.app geocode endpoint to fetch exact lat/lng and formatted address.
    """
    url = f"https://valentin.app/geocode?address={quote_plus(address)}&hl=en&gl=US"
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    
    try:
        r = requests.get(url, headers=headers, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if data.get("status") == "OK" and data.get("results"):
                res = data["results"][0]
                lat = res["geometry"]["location"]["lat"]
                lng = res["geometry"]["location"]["lng"]
                formatted = res.get("formatted_address", address)
                return {
                    "lat": lat,
                    "lng": lng,
                    "address": formatted,
                    "success": True
                }
    except Exception as e:
        pass

    # Fallback to default US center (or approximate coordinates)
    return {
        "lat": 39.8283,
        "lng": -98.5795,
        "address": address,
        "success": False
    }

def generate_uule(lat: float, lng: float) -> str:
    """
    Replicates Valentin.app's UULE generation algorithm for precise Google SERP localization.
    """
    lat_e7 = round(1e7 * lat)
    lng_e7 = round(1e7 * lng)
    now_ms = int(time.time() * 1000)
    timestamp_us = str(1000 * now_ms)
    radius = 150 * 620  # 93000

    payload = (
        f"role:1\n"
        f"producer:12\n"
        f"provenance:6\n"
        f"timestamp:{timestamp_us}\n"
        f"latlng{{\n"
        f"latitude_e7:{lat_e7}\n"
        f"longitude_e7:{lng_e7}\n"
        f"}}\n"
        f"radius:{radius}"
    )

    encoded = base64.b64encode(payload.encode("utf-8")).decode("utf-8")
    uule = "a " + encoded.replace("+", "-").replace("/", "_").rstrip("=")
    return uule

def get_valentin_search_params(keyword: str, location: str) -> dict:
    """
    Generates all necessary Valentin.app localized search parameters.
    """
    geo = geocode_location(location)
    uule = generate_uule(geo["lat"], geo["lng"])
    search_url = (
        f"https://www.google.com/search?q={quote_plus(keyword)}&hl=en&gl=US&pws=0&uule={quote_plus(uule)}"
    )
    return {
        "keyword": keyword,
        "location": geo["address"],
        "lat": geo["lat"],
        "lng": geo["lng"],
        "uule": uule,
        "search_url": search_url
    }
