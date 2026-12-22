"""Read EU energy labels and their registrations in EPREL.

EPREL is the EU's product registry for energy labelling. This library
fetches a registration's details, its label and its product information sheet
from EPREL's public API, and reads the registration number from the QR code
of a label image.

The QR part needs the extra ``[qr]`` (Pillow and zxing-cpp).
"""

from .client import DEFAULT_BASE_URL as DEFAULT_BASE_URL
from .client import EprelClient as EprelClient
from .errors import (
    EprelAuthenticationError as EprelAuthenticationError,
)
from .errors import (
    EprelError as EprelError,
)
from .errors import (
    EprelResponseError as EprelResponseError,
)
from .errors import (
    QrError as QrError,
)
from .models import (
    EprelAsset as EprelAsset,
)
from .models import (
    EprelProduct as EprelProduct,
)
from .models import (
    LightSourceProduct as LightSourceProduct,
)
from .qr import (
    QrResult as QrResult,
)
from .qr import (
    extract_registration_number as extract_registration_number,
)
from .qr import (
    read_registration_number as read_registration_number,
)
