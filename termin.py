import logging
import time
from typing import Final

import bs4
from curl_cffi import requests

from utils import is_date_within_n_days, Location

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

# The city portal answers plain python-requests clients with a 504 after ~60s
# and only serves the real page to browser-like TLS clients. curl_cffi with
# Chrome impersonation is the working path (verified 2026-12-09).
REQUEST_TIMEOUT_SECONDS: Final = 45
REQUEST_RETRIES: Final = 3
RETRY_BACKOFF_SECONDS: Final = 2.0


class SourceError(RuntimeError):
    """Raised when the appointment portal cannot be read reliably."""


def _request(session, method: str, url: str, **kwargs):
    last_error = None
    method_func = getattr(session, method.lower())
    for attempt in range(1, REQUEST_RETRIES + 1):
        try:
            response = method_func(url, timeout=REQUEST_TIMEOUT_SECONDS, **kwargs)
            if response.status_code >= 500:
                last_error = SourceError(f"HTTP {response.status_code} for {url}")
            elif response.status_code >= 400:
                raise SourceError(f"HTTP {response.status_code} for {url}")
            else:
                return response
        except SourceError:
            raise
        except Exception as ex:  # noqa: BLE001 - network errors are retried
            last_error = ex
        if attempt < REQUEST_RETRIES:
            time.sleep(RETRY_BACKOFF_SECONDS * attempt)
    raise SourceError(f"Could not read {url} after {REQUEST_RETRIES} attempts: {last_error}")


def _get(session, url: str, **kwargs):
    return _request(session, "GET", url, **kwargs)


def _post(session, url: str, data, **kwargs):
    return _request(session, "POST", url, data=data, **kwargs)

"""
User agent string for looking for Termine.    
"""
USER_AGENT_STRING: Final = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
)

def aachen_an(loc: Location, year: str, month: str):
    url = ""
    if loc == Location.Katschhof:
        url = f"https://qtermin.de/api/timeslots?date={year}-{month}-01&serviceid=94948&rangesearch=1&caching=false&capacity=1&duration=10&cluster=false&slottype=0&fillcalendarstrategy=0&showavcap=false&appfuture=70&appdeadline=0&appdeadlinewm=0&oneoff=null&msdcm=0&calendarid=57095,57096,57097,74724,74725,133598"
    elif loc == Location.Bahnhofplatz:
        url = f"https://www.qtermin.de/api/timeslots?date={year}-{month}-01&serviceid=94948&rangesearch=1&caching=false&capacity=1&duration=10&cluster=false&slottype=0&fillcalendarstrategy=0&showavcap=false&appfuture=70&appdeadline=0&appdeadlinewm=0&oneoff=null&msdcm=0&calendarid=57003,57091,57092,57093,57094,71058,71059,71060,71061,71062,77257,77289,77291,77292,133608,133610,133607,133612,133614,133615,133616"

    if not url:
        logging.error(f'Invalid location: {loc.value}')
        return False, f'Invalid location: {loc.value}'
    
    
    headers = {"User-Agent": USER_AGENT_STRING, "webid": 'bahnhofplatzkatschhof'}
    try:
        res = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
        res.raise_for_status()
        slots = res.json()
    except Exception as ex:  # noqa: BLE001 - the qtermin host is often unreachable
        message = f'Could not read qtermin.de for {loc.value}: {ex}'
        logging.exception(message)
        return False, message

    message = ''

    for t in slots:
        start = t.get('start', '')
        if len(start) >= 7 and start[5:7] == month:
            message += start[:10]
            message += '\n'

    if message:        
        message = f'Available appointments at {loc.value} in {number_to_month(month)}:\n' + message[:-1]        
        logging.info(message)
        return True, message
    else:                
        message=  f'No available appointment at {loc.value} in {number_to_month(month)}'
        logging.info(message)
        return False, message


def number_to_month(number):
    month_dict = {
        "01": "January",
        "02": "February",
        "03": "March",
        "04": "April",
        "05": "May",
        "06": "June",
        "07": "July",
        "08": "August",
        "09": "September",
        "10": "October",
        "11": "November",
        "12": "December"
    }
    return month_dict.get(number, "Invalid Month")


def format_url_2(soup: bs4.BeautifulSoup, needle: str, form_options_position: int = 0):
    """ Find the form options and format a url for the appropriate entry on 
    the "Auswahl des Anliegens" page of the appointment finder.

    :param soup: bs4.Beautifulsoup to search for the right <h3><h3/> element.
    :param needle: String to search for in a <h3></h3> element.
    :param form_options_position: Some options on the page have multiple elements (students / family / employees, for example)
    """
    url_base = "https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1"
    header_element = soup.find("h3", string=lambda s: needle in s if s else False)
    if header_element:
        next_sibling = header_element.find_next_sibling()
        if next_sibling:
            li_elements = next_sibling.find_all("li")
            if not li_elements or form_options_position >= len(li_elements):
                return False, f"No option at position {form_options_position} for '{needle}'."
            li_id = li_elements[form_options_position].get("id")
            if not li_id:
                return False, f"Option at position {form_options_position} for '{needle}' has no id."
            cnc_id = li_id.split("-")[-1]
            url_2 = f"{url_base}&cnc-{cnc_id}=1"
            logging.info(f"{f'{needle} has cnc id: ' + cnc_id}")
            return True, url_2
        else:
            return False, f"Sibling element to h3 with '{needle}' not found."
    else:
        logging.info(f"Element containing '{needle}' not found.")
        return False, f"Element containing '{needle}' not found."

def _extract_li_primary_label(li: bs4.Tag) -> str:
    raw_text = li.get_text(" ", strip=True)
    # Service labels are followed by long tooltip text; keep the stable prefix.
    split_markers = [" Tooltip ", " Sie können dieses Anliegen ", " 0 Anliegen "]
    label = raw_text
    for marker in split_markers:
        if marker in label:
            label = label.split(marker)[0]
    return " ".join(label.split())


def format_url_by_heading_and_item_text(
    soup: bs4.BeautifulSoup,
    heading_needles: list[str],
    item_text_needles: list[str] | None = None,
    primary_label_needles: list[str] | None = None,
):
    """Find a booking URL by heading + list item text matching."""
    url_base = "https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1"

    for heading in heading_needles:
        header_element = soup.find("h3", string=lambda s: heading in s if s else False)
        if not header_element:
            continue

        next_sibling = header_element.find_next_sibling()
        if not next_sibling:
            continue

        li_elements = next_sibling.find_all("li")
        for li in li_elements:
            li_text = li.get_text(" ", strip=True)
            if not li_text:
                continue
            primary_label = _extract_li_primary_label(li)

            label_ok = True
            if primary_label_needles:
                label_ok = any(needle in primary_label for needle in primary_label_needles)

            text_ok = True
            if item_text_needles:
                text_ok = any(needle in li_text for needle in item_text_needles)

            if not (label_ok and text_ok):
                continue

            li_id = li.get("id")
            if not li_id:
                continue
            cnc_id = li_id.split("-")[-1]
            url_2 = f"{url_base}&cnc-{cnc_id}=1"
            logging.info(
                "Matched heading '%s' label '%s' with cnc id: %s",
                heading,
                primary_label,
                cnc_id,
            )
            return True, url_2

    return False, (
        f"No item match found for headings={heading_needles}, "
        f"item needles={item_text_needles}, label needles={primary_label_needles}"
    )


def parse_suggest_response_text(
    response_text: str,
    available_log_label: str,
    unavailable_msg: str,
    max_days: int | None = None,
):
    if "Kein freier Termin verfügbar" in response_text:
        logging.info(unavailable_msg)
        return False, unavailable_msg

    soup = bs4.BeautifulSoup(response_text, "html.parser")
    div = soup.find("div", {"id": "sugg_accordion"})
    summary_tag = soup.find("summary", id="suggest_details_summary")

    if div:
        h3_tags = div.find_all("h3")
        res_lines = []
        for h in h3_tags:
            text = h.get_text(strip=True)
            if not text:
                continue
            if max_days is None or is_date_within_n_days(text, max_days):
                res_lines.append(text)

        if not res_lines:
            msg = f"There are appointments available for {available_log_label}, but they are not within {max_days} days."
            logging.info(msg)
            return False, msg

        logging.info("Appointment available now in %s!", available_log_label)
        return True, "New appointments are available now\n" + "\n".join(res_lines)

    if summary_tag:
        summary_text = summary_tag.get_text(strip=True)
        if max_days is not None and not is_date_within_n_days(summary_text, max_days):
            msg = f"There are appointments available for {available_log_label}, but they are not within {max_days} days."
            logging.info(msg)
            return False, msg
        logging.info("Appointment available now in %s!", available_log_label)
        logging.info(summary_text)
        return True, "New appointments are available now\n" + summary_text

    msg = f"Cannot find sugg_accordion! Possible new appointments are available now in {available_log_label}"
    logging.info(msg)
    return False, msg


def _extract_loc(soup: bs4.BeautifulSoup, label: str) -> str:
    """Return the booking form's ``loc`` value or raise a clear SourceError."""
    loc_input = soup.find("input", {"name": "loc"})
    if not loc_input or not loc_input.get("value"):
        raise SourceError(f"Source changed: no 'loc' field on the {label} location page.")
    return loc_input.get("value")


def infostelle_verlaengerung_termin():
    """
    Check Infostelle appointments for:
    'Antragstellung Verlängerung/ Erteilung Aufenthaltstitel'
    """
    headers = {"User-Agent": USER_AGENT_STRING}
    session = requests.Session(impersonate="chrome")
    session.headers.update(headers)

    url_1 = "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1"
    url_3 = "https://termine.staedteregion-aachen.de/auslaenderamt/suggest"
    res_1 = _get(session, url_1)
    soup = bs4.BeautifulSoup(res_1.content, "html.parser")

    success, url_2 = format_url_by_heading_and_item_text(
        soup,
        heading_needles=["Infostelle"],
        primary_label_needles=["Beratungs- und Antragsservice"],
        item_text_needles=["Verlängerung/ Erteilung Aufenthaltstitel"],
    )
    if not success:
        return False, url_2

    res_2 = _get(session, url_2)
    soup = bs4.BeautifulSoup(res_2.content, "html.parser")
    loc = _extract_loc(soup, "Infostelle")
    logging.info("Infostelle Verlängerung loc: %s", loc)

    payload = {
        "loc": str(loc),
        "gps_lat": "55.77858",
        "gps_long": "65.07867",
        "select_location": "Ausländeramt Aachen - Aachen Arkaden, Trierer Straße 1, Aachen auswählen",
    }
    _post(session, url_2, payload)
    res_4 = _get(session, url_3)
    return parse_suggest_response_text(
        res_4.text,
        available_log_label="Infostelle Verlängerung/Erteilung Aufenthaltstitel",
        unavailable_msg="No appointment is available in Infostelle Verlängerung/Erteilung Aufenthaltstitel.",
    )


def abholung_termin():
    # The structure of the code is exactly the same as superc_termin, I'm just too lazy to refactor it.
    headers = {"User-Agent": USER_AGENT_STRING}
    session = requests.Session(impersonate="chrome")
    session.headers.update(headers)

    url_1 = 'https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1'        
    url_2 = ''
    url_3 = 'https://termine.staedteregion-aachen.de/auslaenderamt/suggest'
    res_1 = _get(session, url_1)

    # Get RWTH cnc id
    soup = bs4.BeautifulSoup(res_1.content, 'html.parser')
    success, url_2 = format_url_2(soup, "Abholung", 0)
    if success:
        res_2 = _get(session, url_2)
    else:
        return False, url_2

    soup = bs4.BeautifulSoup(res_2.content, 'html.parser')
    loc = _extract_loc(soup, "Abholung")
    logging.info(f'{"Abholung loc: " + loc}')

    payload = {'loc':str(loc), 'gps_lat': '55.77858', 'gps_long': '65.07867', 'select_location': 'Ausländeramt Aachen - Aachen Arkaden, Trierer Straße 1, Aachen auswählen'}
    res_3 = _post(session, url_2, payload)
    res_4 = _get(session, url_3)
    
    if "Kein freier Termin verfügbar" not in res_4.text:        
        
        # get exact termin date
        soup = bs4.BeautifulSoup(res_4.text, 'html.parser')
        div = soup.find("div", {"id": "sugg_accordion"})
        summary_tag = soup.find('summary', id='suggest_details_summary')
        
        if div:
            logging.info(f'{"Appointment available now in Abholung Aufenthaltserlaubnis!"}')
            h3 = div.find_all("h3")
            res = 'New appointments are available now\n'
            flag = False
            for h in h3:
                if is_date_within_n_days(h.text, 50):
                    res += h.text + '\n'
                    flag = True
            if not flag:
                logging.info(f'{"There are appointments available, but they are not within 50 days from today."}')
                return False, "There are appointments available, but they are not within 50 days from today."
            return True, res[:-1]
        elif summary_tag:
            summary_text = summary_tag.get_text(strip=True)
            if is_date_within_n_days(summary_text, 50):                
                logging.info(f'{"Appointment available now in Abholung Aufenthaltserlaubnis!"}')
                logging.info(f'{summary_text}')
                return True, 'New appointments are available now\n' + summary_text
            else:
                logging.info(f'{"There are appointments available, but they are not within 50 days from today."}')
                return False, "There are appointments available, but they are not within 50 days from today."            
        else:
            logging.info(f'{"Cannot find sugg_accordion! Possible new appointments are available now in Abholung Aufenthaltserlaubnis!"}')                
            return False, "Cannot find sugg_accordion! Possible new appointments are available now"
    else:
        logging.info(f'{"No appointment is available in Abholung Aufenthaltserlaubnis."}')                
        return False, "No appointment is available in Abholung Aufenthaltserlaubnis"

def superc_termin(form_pos: int = 0):
    """ Check if appointments are available at the Außenstelle SuperC.
    
    param: form_pos: There are 3 Anliegen to select. 0 for students, 1 for family, 2 for employees. 
    """
    form_labels = {
        0: "RWTH Studenten",
        1: "RWTH Familienangehörige",
        2: "RWTH Mitarbeitende & Forschende"
    }

    if form_pos not in form_labels:
        logging.error(f"Invalid form_pos: {form_pos}. Must be 0, 1, or 2")
        return False, "Invalid request type"
    
    form_label = form_labels[form_pos]
    logging.info(f"Checking SuperC appointments for: {form_label}")

    headers = {"User-Agent": USER_AGENT_STRING}
    session = requests.Session(impersonate="chrome")
    session.headers.update(headers)

    url_1 = 'https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1'        
    url_2 = ''
    url_3 = 'https://termine.staedteregion-aachen.de/auslaenderamt/suggest'
    res_1 = _get(session, url_1)

    # Get RWTH cnc id
    soup = bs4.BeautifulSoup(res_1.content, 'html.parser')         
    success, url_2 = format_url_2(soup, "Super C", form_pos)
    if success:
        res_2 = _get(session, url_2)
    else:
        return False, url_2

    soup = bs4.BeautifulSoup(res_2.content, 'html.parser')
    loc = _extract_loc(soup, "SuperC")
    logging.info(f'{"Super C loc: " + loc}')

    payload = {'loc':str(loc), 'gps_lat': '55.77858', 'gps_long': '65.07867', 'select_location': 'Ausländeramt Aachen - Außenstelle RWTH auswählen'}
    res_3 = _post(session, url_2, payload)
    res_4 = _get(session, url_3)
    
    if "Kein freier Termin verfügbar" not in res_4.text:        
        
        # get exact termin date
        soup = bs4.BeautifulSoup(res_4.text, 'html.parser')
        div = soup.find("div", {"id": "sugg_accordion"})
        summary_tag = soup.find('summary', id='suggest_details_summary')
        
        if div:
            # logging.info(f'{"Appointment available now in SuperC!"}')
            logging.info(f"Appointments found for {form_label} at SuperC!")
            h3 = div.find_all("h3")
            # res = 'New appointments are available now\n'
            res = f'New appointments available for {form_label}:\n'
            for h in h3:
                res += h.text + '\n'             
            return True, res[:-1]
        elif summary_tag:
            summary_text = summary_tag.get_text(strip=True)
            logging.info(f'{"Appointment available now in SuperC!"}')            
            logging.info(f"Immediate availability for {form_label} at SuperC!")
            return True, f'{form_label}:\n{summary_text}'
        else:
            logging.info(f'{"Cannot find sugg_accordion! Possible new appointments are available now in SuperC!"}')                
            return False, "Cannot find sugg_accordion! Possible new appointments are available now"
    else:        
        logging.info(f"No appointments available for {form_label} at SuperC")       
        return False, f"No available slots for {form_label} at this time"

def fh_termin():
    user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"    
    headers = {"User-Agent": user_agent}
    session = requests.Session(impersonate="chrome")
    session.headers.update(headers)

    url_1 = 'https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1'        
    url_2 = ''
    url_3 = 'https://termine.staedteregion-aachen.de/auslaenderamt/suggest'
    res_1 = _get(session, url_1)

    # Get RWTH cnc id
    soup = bs4.BeautifulSoup(res_1.content, 'html.parser')         
    header_element = soup.find('h3', string=lambda s: 'Fachhochschule Aachen' in s if s else False)
    
    if header_element:        
        next_sibling = header_element.find_next_sibling()
        if next_sibling:
            li_elements = next_sibling.find_all('li')
            if not li_elements or not li_elements[0].get('id'):
                return False, "Source changed: 'Fachhochschule Aachen' has no selectable option."
            cnc_id = li_elements[0].get('id').split('-')[-1]
            url_2 = f'https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1&cnc-{cnc_id}=1'
            logging.info(f'{"Fachhochschule Aachen cnc id: " + cnc_id}')
    else:
        logging.info("Element containing 'Fachhochschule Aachen' not found.")
        return False, "Element containing 'Fachhochschule Aachen' not found."
        
    res_2 = _get(session, url_2)

    soup = bs4.BeautifulSoup(res_2.content, 'html.parser')
    loc = _extract_loc(soup, "Fachhochschule Aachen")
    logging.info(f'{"Fachhochschule Aachen loc: " + loc}')

    payload = {
        'loc': str(loc),
        'gps_lat': '55.77858',
        'gps_long': '65.07867',
        # HBF appointments have moved to Aachen Arkaden.
        'select_location': 'Ausländeramt Aachen - Aachen Arkaden, Trierer Straße 1, Aachen auswählen',
    }
    res_3 = _post(session, url_2, payload)
    res_4 = _get(session, url_3)
    
    if "Kein freier Termin verfügbar" not in res_4.text:        
        
        # get exact termin date
        soup = bs4.BeautifulSoup(res_4.text, 'html.parser')
        div = soup.find("div", {"id": "sugg_accordion"})
        summary_tag = soup.find('summary', id='suggest_details_summary')
        
        if div:
            logging.info(f'{"Appointment available now in Fachhochschule Aachen!"}')
            h3 = div.find_all("h3")
            res = 'New appointments are available now\n'
            for h in h3:
                res += h.text + '\n'             
            return True, res[:-1]
        elif summary_tag:
            summary_text = summary_tag.get_text(strip=True)
            logging.info(f'{"Appointment available now in Fachhochschule Aachen!"}')
            logging.info(f'{summary_text}')
            return True, 'New appointments are available now\n' + summary_text
        else:
            logging.info(f'{"Cannot find sugg_accordion! Possible new appointments are available now in Fachhochschule Aachen!"}')                
            return False, "Cannot find sugg_accordion! Possible new appointments are available now"
    else:
        logging.info(f'{"No appointment is available in Fachhochschule Aachen."}')                
        return False, "No appointment is available in Fachhochschule Aachen"

# The old "Aufenthalt" services (Team 1/2/3) no longer exist on the city
# portal as of 2026-12.  These are the services that are actually bookable
# under "Einladung/Visa" today.  We do NOT fall back to an unrelated service:
# if a label disappears, the check reports "source changed" instead of
# silently notifying the wrong channel.
ARKADEN_SERVICES: Final = {
    "einladung_vor_ort": {
        "heading": "Einladung/Visa",
        "label": "Verpflichtungserklärung/ Einladung (Antragstellung vor Ort)",
        "display": "Aachen Arkaden – Einladung/Visa (vor Ort)",
    },
    "einladung_video": {
        "heading": "Einladung/Visa",
        "label": "Verpflichtungserklärung/ Einladung (Videotermin)",
        "display": "Aachen Arkaden – Einladung/Visa (Videotermin)",
    },
}


def get_service_url(res_1, heading: str, label_contains: str):
    """Resolve a select2 option to a location URL by heading + label.

    Returns None when the heading or label is missing, so callers can report
    a changed portal instead of guessing another service.
    """
    soup = bs4.BeautifulSoup(res_1.content, 'html.parser')
    header_element = soup.find('h3', string=lambda s: heading in s if s else False)
    if not header_element:
        logging.info("Heading '%s' not found on select2 page.", heading)
        return None

    next_sibling = header_element.find_next_sibling()
    if not next_sibling:
        logging.info("Heading '%s' has no option list.", heading)
        return None

    for li in next_sibling.find_all('li'):
        if not li.get('id'):
            continue
        li_text = li.get_text(' ', strip=True)
        if label_contains in li_text:
            cnc_id = li.get('id').split('-')[-1]
            url_2 = (
                'https://termine.staedteregion-aachen.de/auslaenderamt/location'
                f'?mdt=89&select_cnc=1&cnc-{cnc_id}=1'
            )
            logging.info("Resolved '%s' / '%s' to cnc id %s", heading, label_contains, cnc_id)
            return url_2

    logging.info("Label '%s' not found under heading '%s'.", label_contains, heading)
    return None


def aachen_hbf_termin(service_key: str):
    """Check one of the current Aachen Arkaden services.

    ``service_key`` is a key of ARKADEN_SERVICES (not a legacy "Team N").
    """
    service = ARKADEN_SERVICES.get(service_key)
    if not service:
        return False, f"Unknown Arkaden service: {service_key}"

    user_agent = USER_AGENT_STRING
    headers = {"User-Agent": user_agent}
    session = requests.Session(impersonate="chrome")
    session.headers.update(headers)

    url_1 = 'https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1'
    url_3 = 'https://termine.staedteregion-aachen.de/auslaenderamt/suggest'
    res_1 = _get(session, url_1)

    url_2 = get_service_url(res_1, service["heading"], service["label"])
    if not url_2:
        return False, (
            f"Source changed: '{service['label']}' is no longer listed on the city portal. "
            "No notification was sent."
        )

    res_2 = _get(session, url_2)
    soup = bs4.BeautifulSoup(res_2.content, 'html.parser')
    loc_input = soup.find('input', {'name': 'loc'})
    if not loc_input or not loc_input.get('value'):
        return False, "Source changed: the location page has no 'loc' field."
    loc = loc_input.get('value')
    logging.info("%s loc: %s", service["display"], loc)

    payload = {
        'loc': str(loc),
        'gps_lat': '55.77858',
        'gps_long': '65.07867',
        # Arkaden appointments are booked at the Aachen Arkaden location.
        'select_location': 'Ausländeramt Aachen - Aachen Arkaden, Trierer Straße 1, Aachen auswählen',
    }
    _post(session, url_2, payload)
    res_4 = _get(session, url_3)

    if "Kein freier Termin verfügbar" not in res_4.text:
        soup = bs4.BeautifulSoup(res_4.text, 'html.parser')
        div = soup.find("div", {"id": "sugg_accordion"})
        summary_tag = soup.find('summary', id='suggest_details_summary')

        if div:
            h3 = div.find_all("h3")
            res = f'{service["display"]}\n'
            for h in h3:
                res += h.text + '\n'
            logging.info(res[:-1])
            return True, res[:-1]
        elif summary_tag:
            summary_text = summary_tag.get_text(strip=True)
            logging.info('Appointment available now at %s', service["display"])
            logging.info(summary_text)
            return True, f'{service["display"]}\n' + summary_text
        else:
            logging.info('Cannot find sugg_accordion! Possible new appointments at %s', service["display"])
            return False, (
                "Cannot find sugg_accordion! Possible new appointments are available now at "
                f"{service['display']}"
            )
    else:
        logging.info('No appointment is available at %s.', service["display"])
        return False, f'No appointment is available at {service["display"]}.'


# superc_termin(1)
# aachen_hbf_termin('Team 1')
# aachen_hbf_termin('Team 2')
# aachen_hbf_termin('Team 3')
# for key, value in hbf_url.items():
#     aachen_hbf_termin(key, value)


