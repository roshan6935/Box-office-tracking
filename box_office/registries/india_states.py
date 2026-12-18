from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CityTarget:
    name: str
    bms_slug: str
    bms_region_code: str
    district_city: str


# Complete registry of all 28 Indian States + 8 Union Territories.
# The BMS and District providers also support dynamic city discovery to pick up
# smaller tier-3/4 towns within each state automatically.
INDIA_STATES_REGISTRY: dict[str, list[CityTarget]] = {
    "Andhra Pradesh": [
        CityTarget("Visakhapatnam", "visakhapatnam", "VIZG", "visakhapatnam"),
        CityTarget("Vijayawada", "vijayawada", "VIJA", "vijayawada"),
        CityTarget("Guntur", "guntur", "GUNT", "guntur"),
        CityTarget("Tirupati", "tirupati", "TIRU", "tirupati"),
        CityTarget("Kakinada", "kakinada", "KAKI", "kakinada"),
        CityTarget("Rajahmundry", "rajahmundry", "RAJA", "rajahmundry"),
        CityTarget("Nellore", "nellore", "NELL", "nellore"),
        CityTarget("Kurnool", "kurnool", "KURN", "kurnool"),
    ],
    "Arunachal Pradesh": [
        CityTarget("Itanagar", "itanagar", "ITAN", "itanagar"),
    ],
    "Assam": [
        CityTarget("Guwahati", "guwahati", "GUWA", "guwahati"),
        CityTarget("Silchar", "silchar", "SILC", "silchar"),
        CityTarget("Dibrugarh", "dibrugarh", "DIBR", "dibrugarh"),
        CityTarget("Jorhat", "jorhat", "JORH", "jorhat"),
    ],
    "Bihar": [
        CityTarget("Patna", "patna", "PATN", "patna"),
        CityTarget("Gaya", "gaya", "GAYA", "gaya"),
        CityTarget("Muzaffarpur", "muzaffarpur", "MUZA", "muzaffarpur"),
        CityTarget("Bhagalpur", "bhagalpur", "BHAG", "bhagalpur"),
    ],
    "Chhattisgarh": [
        CityTarget("Raipur", "raipur", "RAIP", "raipur"),
        CityTarget("Bilaspur", "bilaspur", "BILA", "bilaspur"),
        CityTarget("Bhilai", "bhilai", "BHIL", "bhilai"),
    ],
    "Goa": [
        CityTarget("Goa", "goa", "GOA", "goa"),
    ],
    "Gujarat": [
        CityTarget("Ahmedabad", "ahmedabad", "AHD", "ahmedabad"),
        CityTarget("Surat", "surat", "SURT", "surat"),
        CityTarget("Vadodara", "vadodara", "VADO", "vadodara"),
        CityTarget("Rajkot", "rajkot", "RAJK", "rajkot"),
        CityTarget("Gandhinagar", "gandhinagar", "GAND", "gandhinagar"),
        CityTarget("Bhavnagar", "bhavnagar", "BHAV", "bhavnagar"),
    ],
    "Haryana": [
        CityTarget("Gurugram", "ncr", "NCR", "gurugram"),
        CityTarget("Faridabad", "ncr", "NCR", "faridabad"),
        CityTarget("Panchkula", "chandigarh", "CHD", "panchkula"),
        CityTarget("Hisar", "hisar", "HISA", "hisar"),
        CityTarget("Rohtak", "rohtak", "ROHT", "rohtak"),
    ],
    "Himachal Pradesh": [
        CityTarget("Shimla", "shimla", "SHIM", "shimla"),
        CityTarget("Dharamshala", "dharamshala", "DHAR", "dharamshala"),
        CityTarget("Solan", "solan", "SOLA", "solan"),
    ],
    "Jharkhand": [
        CityTarget("Ranchi", "ranchi", "RANC", "ranchi"),
        CityTarget("Jamshedpur", "jamshedpur", "JAMS", "jamshedpur"),
        CityTarget("Dhanbad", "dhanbad", "DHAN", "dhanbad"),
    ],
    "Karnataka": [
        CityTarget("Bengaluru", "bengaluru", "BANG", "bengaluru"),
        CityTarget("Mysuru", "mysuru", "MYS", "mysuru"),
        CityTarget("Mangaluru", "mangaluru", "MANG", "mangaluru"),
        CityTarget("Hubballi", "hubli", "HUBL", "hubballi"),
        CityTarget("Belagavi", "belagavi", "BELA", "belagavi"),
    ],
    "Kerala": [
        CityTarget("Kochi", "kochi", "KOCH", "kochi"),
        CityTarget("Thiruvananthapuram", "trivandrum", "TRIV", "thiruvananthapuram"),
        CityTarget("Kozhikode", "kozhikode", "KOZH", "kozhikode"),
        CityTarget("Thrissur", "thrissur", "THRI", "thrissur"),
        CityTarget("Kollam", "kollam", "KOLL", "kollam"),
    ],
    "Madhya Pradesh": [
        CityTarget("Indore", "indore", "INDO", "indore"),
        CityTarget("Bhopal", "bhopal", "BHOP", "bhopal"),
        CityTarget("Gwalior", "gwalior", "GWAL", "gwalior"),
        CityTarget("Jabalpur", "jabalpur", "JABA", "jabalpur"),
    ],
    "Maharashtra": [
        CityTarget("Mumbai", "mumbai", "MUMBAI", "mumbai"),
        CityTarget("Pune", "pune", "PUNE", "pune"),
        CityTarget("Nagpur", "nagpur", "NAGP", "nagpur"),
        CityTarget("Nashik", "nashik", "NASH", "nashik"),
        CityTarget("Aurangabad", "aurangabad", "AURA", "aurangabad"),
        CityTarget("Kolhapur", "kolhapur", "KOLH", "kolhapur"),
        CityTarget("Solapur", "solapur", "SOLP", "solapur"),
    ],
    "Manipur": [
        CityTarget("Imphal", "imphal", "IMPH", "imphal"),
    ],
    "Meghalaya": [
        CityTarget("Shillong", "shillong", "SHIL", "shillong"),
    ],
    "Mizoram": [
        CityTarget("Aizawl", "aizawl", "AIZA", "aizawl"),
    ],
    "Nagaland": [
        CityTarget("Dimapur", "dimapur", "DIMA", "dimapur"),
    ],
    "Odisha": [
        CityTarget("Bhubaneswar", "bhubaneswar", "BHUB", "bhubaneswar"),
        CityTarget("Cuttack", "cuttack", "CUTT", "cuttack"),
        CityTarget("Rourkela", "rourkela", "ROUR", "rourkela"),
        CityTarget("Sambalpur", "sambalpur", "SAMB", "sambalpur"),
    ],
    "Punjab": [
        CityTarget("Ludhiana", "ludhiana", "LUDH", "ludhiana"),
        CityTarget("Amritsar", "amritsar", "AMRI", "amritsar"),
        CityTarget("Jalandhar", "jalandhar", "JALA", "jalandhar"),
        CityTarget("Mohali", "chandigarh", "CHD", "mohali"),
        CityTarget("Patiala", "patiala", "PATI", "patiala"),
    ],
    "Rajasthan": [
        CityTarget("Jaipur", "jaipur", "JAIP", "jaipur"),
        CityTarget("Jodhpur", "jodhpur", "JODH", "jodhpur"),
        CityTarget("Udaipur", "udaipur", "UDAI", "udaipur"),
        CityTarget("Kota", "kota", "KOTA", "kota"),
        CityTarget("Ajmer", "ajmer", "AJME", "ajmer"),
    ],
    "Sikkim": [
        CityTarget("Gangtok", "gangtok", "GANG", "gangtok"),
    ],
    "Tamil Nadu": [
        CityTarget("Chennai", "chennai", "CHEN", "chennai"),
        CityTarget("Coimbatore", "coimbatore", "COIM", "coimbatore"),
        CityTarget("Madurai", "madurai", "MADU", "madurai"),
        CityTarget("Tiruchirappalli", "trichy", "TRIC", "trichy"),
        CityTarget("Salem", "salem", "SALE", "salem"),
        CityTarget("Vellore", "vellore", "VELL", "vellore"),
    ],
    "Telangana": [
        CityTarget("Hyderabad", "hyderabad", "HYD", "hyderabad"),
        CityTarget("Warangal", "warangal", "WARA", "warangal"),
        CityTarget("Nizamabad", "nizamabad", "NIZA", "nizamabad"),
        CityTarget("Karimnagar", "karimnagar", "KARI", "karimnagar"),
        CityTarget("Khammam", "khammam", "KHAM", "khammam"),
    ],
    "Tripura": [
        CityTarget("Agartala", "agartala", "AGAR", "agartala"),
    ],
    "Uttar Pradesh": [
        CityTarget("Lucknow", "lucknow", "LUCK", "lucknow"),
        CityTarget("Noida", "ncr", "NCR", "noida"),
        CityTarget("Kanpur", "kanpur", "KANP", "kanpur"),
        CityTarget("Varanasi", "varanasi", "VARA", "varanasi"),
        CityTarget("Agra", "agra", "AGRA", "agra"),
        CityTarget("Prayagraj", "prayagraj", "PRAY", "prayagraj"),
        CityTarget("Meerut", "meerut", "MEER", "meerut"),
    ],
    "Uttarakhand": [
        CityTarget("Dehradun", "dehradun", "DEHR", "dehradun"),
        CityTarget("Haridwar", "haridwar", "HARI", "haridwar"),
        CityTarget("Haldwani", "haldwani", "HALD", "haldwani"),
    ],
    "West Bengal": [
        CityTarget("Kolkata", "kolkata", "KOLK", "kolkata"),
        CityTarget("Siliguri", "siliguri", "SILI", "siliguri"),
        CityTarget("Durgapur", "durgapur", "DURG", "durgapur"),
        CityTarget("Asansol", "asansol", "ASAN", "asansol"),
    ],
    # Union Territories
    "Delhi NCR": [
        CityTarget("New Delhi", "ncr", "NCR", "delhi"),
    ],
    "Chandigarh": [
        CityTarget("Chandigarh", "chandigarh", "CHD", "chandigarh"),
    ],
    "Jammu & Kashmir": [
        CityTarget("Jammu", "jammu", "JAMM", "jammu"),
        CityTarget("Srinagar", "srinagar", "SRIN", "srinagar"),
    ],
    "Puducherry": [
        CityTarget("Puducherry", "puducherry", "PUDU", "puducherry"),
    ],
    "Andaman & Nicobar": [
        CityTarget("Port Blair", "port-blair", "PORT", "port-blair"),
    ],
    "Dadra & Nagar Haveli and Daman & Diu": [
        CityTarget("Silvassa", "silvassa", "SILV", "silvassa"),
    ],
    "Ladakh": [
        CityTarget("Leh", "leh", "LEH", "leh"),
    ],
    "Lakshadweep": [
        CityTarget("Kavaratti", "kavaratti", "KAVA", "kavaratti"),
    ],
}


def get_all_states() -> list[str]:
    return list(INDIA_STATES_REGISTRY.keys())
