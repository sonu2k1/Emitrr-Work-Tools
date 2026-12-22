"""
US 50-State + DC Physical Therapy Hub Directory & Valentin.app Geocoder.
"""

from urllib.parse import quote_plus
import requests

# All 50 US States + DC with major metro/city hubs for deep state-wide coverage
US_STATES_HUBS = {
    "AL": ("Alabama", ["Birmingham, AL", "Montgomery, AL", "Huntsville, AL", "Mobile, AL", "Tuscaloosa, AL"]),
    "AK": ("Alaska", ["Anchorage, AK", "Fairbanks, AK", "Juneau, AK"]),
    "AZ": ("Arizona", ["Phoenix, AZ", "Tucson, AZ", "Mesa, AZ", "Scottsdale, AZ", "Chandler, AZ", "Gilbert, AZ"]),
    "AR": ("Arkansas", ["Little Rock, AR", "Fayetteville, AR", "Fort Smith, AR", "Springdale, AR", "Jonesboro, AR"]),
    "CA": ("California", ["Los Angeles, CA", "San Diego, CA", "San Jose, CA", "San Francisco, CA", "Sacramento, CA", "Fresno, CA", "Irvine, CA", "Pasadena, CA"]),
    "CO": ("Colorado", ["Denver, CO", "Colorado Springs, CO", "Aurora, CO", "Boulder, CO", "Fort Collins, CO"]),
    "CT": ("Connecticut", ["Hartford, CT", "New Haven, CT", "Stamford, CT", "Bridgeport, CT", "Norwalk, CT"]),
    "DE": ("Delaware", ["Wilmington, DE", "Dover, DE", "Newark, DE"]),
    "FL": ("Florida", ["Miami, FL", "Orlando, FL", "Tampa, FL", "Jacksonville, FL", "Fort Lauderdale, FL", "Boca Raton, FL", "Sarasota, FL"]),
    "GA": ("Georgia", ["Atlanta, GA", "Augusta, GA", "Savannah, GA", "Alpharetta, GA", "Marietta, GA"]),
    "HI": ("Hawaii", ["Honolulu, HI", "Kailua, HI", "Hilo, HI"]),
    "ID": ("Idaho", ["Boise, ID", "Meridian, ID", "Nampa, ID", "Idaho Falls, ID"]),
    "IL": ("Illinois", ["Chicago, IL", "Naperville, IL", "Aurora, IL", "Schaumburg, IL", "Rockford, IL"]),
    "IN": ("Indiana", ["Indianapolis, IN", "Fort Wayne, IN", "Carmel, IN", "Evansville, IN", "South Bend, IN"]),
    "IA": ("Iowa", ["Des Moines, IA", "Cedar Rapids, IA", "Davenport, IA", "Iowa City, IA"]),
    "KS": ("Kansas", ["Wichita, KS", "Overland Park, KS", "Kansas City, KS", "Topeka, KS"]),
    "KY": ("Kentucky", ["Louisville, KY", "Lexington, KY", "Bowling Green, KY", "Covington, KY"]),
    "LA": ("Louisiana", ["New Orleans, LA", "Baton Rouge, LA", "Shreveport, LA", "Lafayette, LA"]),
    "ME": ("Maine", ["Portland, ME", "Bangor, ME", "Lewiston, ME"]),
    "MD": ("Maryland", ["Baltimore, MD", "Bethesda, MD", "Rockville, MD", "Columbia, MD", "Annapolis, MD"]),
    "MA": ("Massachusetts", ["Boston, MA", "Worcester, MA", "Cambridge, MA", "Springfield, MA", "Newton, MA"]),
    "MI": ("Michigan", ["Detroit, MI", "Grand Rapids, MI", "Ann Arbor, MI", "Troy, MI", "Lansing, MI"]),
    "MN": ("Minnesota", ["Minneapolis, MN", "St. Paul, MN", "Rochester, MN", "Bloomington, MN", "Duluth, MN"]),
    "MS": ("Mississippi", ["Jackson, MS", "Gulfport, MS", "Hattiesburg, MS", "Biloxi, MS"]),
    "MO": ("Missouri", ["Kansas City, MO", "St. Louis, MO", "Springfield, MO", "Columbia, MO"]),
    "MT": ("Montana", ["Billings, MT", "Missoula, MT", "Bozeman, MT", "Great Falls, MT"]),
    "NE": ("Nebraska", ["Omaha, NE", "Lincoln, NE", "Bellevue, NE"]),
    "NV": ("Nevada", ["Las Vegas, NV", "Reno, NV", "Henderson, NV"]),
    "NH": ("New Hampshire", ["Manchester, NH", "Nashua, NH", "Concord, NH", "Portsmouth, NH"]),
    "NJ": ("New Jersey", ["Newark, NJ", "Jersey City, NJ", "Cherry Hill, NJ", "Princeton, NJ", "Morristown, NJ"]),
    "NM": ("New Mexico", ["Albuquerque, NM", "Santa Fe, NM", "Las Cruces, NM"]),
    "NY": ("New York", ["New York, NY", "Brooklyn, NY", "Buffalo, NY", "Rochester, NY", "Albany, NY", "White Plains, NY"]),
    "NC": ("North Carolina", ["Charlotte, NC", "Raleigh, NC", "Durham, NC", "Greensboro, NC", "Asheville, NC"]),
    "ND": ("North Dakota", ["Fargo, ND", "Bismarck, ND", "Grand Forks, ND"]),
    "OH": ("Ohio", ["Columbus, OH", "Cleveland, OH", "Cincinnati, OH", "Dayton, OH", "Toledo, OH"]),
    "OK": ("Oklahoma", ["Oklahoma City, OK", "Tulsa, OK", "Norman, OK", "Edmond, OK"]),
    "OR": ("Oregon", ["Portland, OR", "Eugene, OR", "Salem, OR", "Bend, OR"]),
    "PA": ("Pennsylvania", ["Philadelphia, PA", "Pittsburgh, PA", "Allentown, PA", "Harrisburg, PA", "King of Prussia, PA"]),
    "RI": ("Rhode Island", ["Providence, RI", "Warwick, RI", "Cranston, RI"]),
    "SC": ("South Carolina", ["Charleston, SC", "Columbia, SC", "Greenville, SC", "Myrtle Beach, SC"]),
    "SD": ("South Dakota", ["Sioux Falls, SD", "Rapid City, SD"]),
    "TN": ("Tennessee", ["Nashville, TN", "Memphis, TN", "Knoxville, TN", "Chattanooga, TN", "Franklin, TN"]),
    "TX": ("Texas", ["Houston, TX", "Dallas, TX", "Austin, TX", "San Antonio, TX", "Fort Worth, TX", "Plano, TX", "Frisco, TX"]),
    "UT": ("Utah", ["Salt Lake City, UT", "Provo, UT", "Sandy, UT", "Ogden, UT"]),
    "VT": ("Vermont", ["Burlington, VT", "South Burlington, VT", "Montpelier, VT"]),
    "VA": ("Virginia", ["Virginia Beach, VA", "Richmond, VA", "Arlington, VA", "Fairfax, VA", "Roanoke, VA"]),
    "WA": ("Washington", ["Seattle, WA", "Bellevue, WA", "Tacoma, WA", "Spokane, WA", "Vancouver, WA"]),
    "WV": ("West Virginia", ["Charleston, WV", "Morgantown, WV", "Huntington, WV"]),
    "WI": ("Wisconsin", ["Milwaukee, WI", "Madison, WI", "Green Bay, WI", "Brookfield, WI"]),
    "WY": ("Wyoming", ["Cheyenne, WY", "Casper, WY", "Jackson, WY"]),
    "DC": ("District of Columbia", ["Washington, DC"]),
}


def resolve_state_input(state_str: str):
    """Resolve either a 2-letter code ('TX') or full state name ('Texas') to (code, full_name, cities)."""
    s = state_str.strip()
    upper = s.upper()
    if upper in US_STATES_HUBS:
        name, cities = US_STATES_HUBS[upper]
        return upper, name, cities
    lower = s.lower()
    for code, (name, cities) in US_STATES_HUBS.items():
        if name.lower() == lower:
            return code, name, cities
    return None, None, None


def geocode_location(address: str) -> dict:
    """Uses valentin.app geocode endpoint to fetch exact lat/lng and formatted address."""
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
                loc = res["geometry"]["location"]
                return {
                    "lat": loc["lat"],
                    "lng": loc["lng"],
                    "address": res.get("formatted_address", address),
                    "success": True,
                }
    except Exception:
        pass
    return {"lat": 39.8283, "lng": -98.5795, "address": address, "success": False}
