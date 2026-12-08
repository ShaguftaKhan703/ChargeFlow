
import os
import csv
import random
import sys
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from locust import HttpUser, between, events, task

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from service_access import internal_headers


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

BASE_URL = os.getenv(
    "CHARGEFLOW_BASE_URL",
    "http://127.0.0.1:18081",
)

USER_IDS = [
    int(value.strip())
    for value in os.getenv(
        "CHARGEFLOW_USER_IDS",
        ",".join(map(str, range(1, 21))),
    ).split(",")
    if value.strip()
]

STATION_IDS = [
    int(value.strip())
    for value in os.getenv(
        "CHARGEFLOW_STATION_IDS",
        "1,2,3",
    ).split(",")
    if value.strip()
]

CHARGER_IDS = [
    int(value.strip())
    for value in os.getenv(
        "CHARGEFLOW_CHARGER_IDS",
        "1,2,3,4,5,6",
    ).split(",")
    if value.strip()
]

if not USER_IDS or not STATION_IDS or not CHARGER_IDS:
    raise ValueError(
        "Configure at least one user, station, and charger ID."
    )

if len(USER_IDS) != len(set(USER_IDS)):
    raise ValueError("USER_IDS must contain unique IDs.")

# Assign each virtual user a distinct ID in this Locust process.
USER_ID_ITERATOR = iter(USER_IDS)

BOOKING_WINDOW_MINUTES = 30

# Override with CHARGEFLOW_BOOKING_DATE=YYYY-MM-DD when needed.
BOOKING_DATE = os.getenv(
    "CHARGEFLOW_BOOKING_DATE",
    (datetime.now(timezone.utc).date() + timedelta(days=7)).isoformat(),
)

try:
    datetime.strptime(BOOKING_DATE, "%Y-%m-%d")
except ValueError as exc:
    raise ValueError(
        "CHARGEFLOW_BOOKING_DATE must use YYYY-MM-DD format."
    ) from exc

EXPECTED_CONFLICTS = (409,)

# Separate business-conflict counters.
EXPECTED_CONFLICT_COUNTS = defaultdict(int)

# Track queue leave operations where the queue entry
# was already absent.
QUEUE_LEAVE_ALREADY_ABSENT = 0

# Track cleanup outcomes.
QUEUE_CLEANUP_SUCCESSES = 0
QUEUE_CLEANUP_FAILURES = 0

# Expected conflict CSV output path.
CONFLICT_REPORT_PATH = os.getenv(
    "CHARGEFLOW_CONFLICTS_CSV",
    "results/expected-conflicts.csv",
)


# ---------------------------------------------------------
# Expected conflict reporting
# ---------------------------------------------------------

def report_expected_conflicts(environment, **kwargs):
    """Print and export expected business conflicts."""

    total_conflicts = sum(EXPECTED_CONFLICT_COUNTS.values())

    print("\n")
    print("=" * 55)
    print("CHARGEFLOW EXPECTED BUSINESS CONFLICT SUMMARY")
    print("=" * 55)

    if total_conflicts == 0:
        print("No expected HTTP 409 conflicts occurred.")

    for operation, count in sorted(
        EXPECTED_CONFLICT_COUNTS.items()
    ):
        print(f"{operation}: {count}")

    print(f"Total expected HTTP 409 conflicts: {total_conflicts}")

    print(
        "Queue leave - entry already absent: "
        f"{QUEUE_LEAVE_ALREADY_ABSENT}"
    )

    print(f"Queue cleanup successes: {QUEUE_CLEANUP_SUCCESSES}")
    print(f"Queue cleanup failures: {QUEUE_CLEANUP_FAILURES}")

    print("=" * 55)

    output_directory = os.path.dirname(CONFLICT_REPORT_PATH)

    if output_directory:
        os.makedirs(output_directory, exist_ok=True)

    with open(
        CONFLICT_REPORT_PATH,
        "w",
        newline="",
        encoding="utf-8",
    ) as csv_file:

        writer = csv.writer(csv_file)

        writer.writerow([
            "Operation",
            "Count",
            "Classification",
        ])

        for operation, count in sorted(
            EXPECTED_CONFLICT_COUNTS.items()
        ):
            writer.writerow([
                operation,
                count,
                "Expected HTTP 409 business conflict",
            ])

        writer.writerow([
            "Total expected conflicts",
            total_conflicts,
            "Expected business outcomes",
        ])

        writer.writerow([
            "Queue leave - entry already absent",
            QUEUE_LEAVE_ALREADY_ABSENT,
            "Expected queue-entry-already-absent outcome",
        ])

        writer.writerow([
            "Queue cleanup successes",
            QUEUE_CLEANUP_SUCCESSES,
            "Successful cleanup operations",
        ])

        writer.writerow([
            "Queue cleanup failures",
            QUEUE_CLEANUP_FAILURES,
            "Unexpected cleanup failures",
        ])

    print(f"Conflict report saved to: {CONFLICT_REPORT_PATH}")
    print("These are business outcomes, not system failures.")
    print("=" * 55)


events.test_stop.add_listener(report_expected_conflicts)


# ---------------------------------------------------------
# ChargeFlow Locust User
# ---------------------------------------------------------

class ChargeFlowUser(HttpUser):
    """
    ChargeFlow workload based on the project proposal.

    Request distribution:

      40% station/charger availability
      20% reservation and queue status reads
      15% reservation creation
      15% queue join/leave
      10% status updates
    """

    host = BASE_URL
    wait_time = between(0.01, 0.05)

    def on_start(self):
        self.client.headers.update(internal_headers())
        # Assign a unique seeded database identity to this
        # virtual user within the current Locust process.
        try:
            self.user_id = next(USER_ID_ITERATOR)
        except StopIteration:
            raise RuntimeError(
                "Not enough configured user IDs for all Locust users. "
                "Provide more unique IDs using CHARGEFLOW_USER_IDS."
            )

        self.active_queue_station = None
        self.created_reservations = []

    def on_stop(self):
        """Leave any active queue entry when this virtual user stops."""
        global QUEUE_LEAVE_ALREADY_ABSENT
        global QUEUE_CLEANUP_SUCCESSES
        global QUEUE_CLEANUP_FAILURES

        if self.active_queue_station is None:
            return

        station_id = self.active_queue_station

        try:
            with self.client.delete(
                f"/api/queue/queues/{station_id}/leave",
                params={"user_id": self.user_id},
                name="/api/queue/queues/[station_id]/leave [cleanup]",
                catch_response=True,
            ) as response:

                if response.status_code == 200:
                    QUEUE_CLEANUP_SUCCESSES += 1
                    self.active_queue_station = None
                    response.success()

                elif response.status_code == 404:
                    QUEUE_LEAVE_ALREADY_ABSENT += 1
                    QUEUE_CLEANUP_SUCCESSES += 1
                    self.active_queue_station = None
                    response.success()

                else:
                    QUEUE_CLEANUP_FAILURES += 1
                    response.failure(
                        "Queue cleanup: unexpected HTTP "
                        f"{response.status_code}"
                    )

        except Exception:
            QUEUE_CLEANUP_FAILURES += 1
            raise

    # -----------------------------------------------------
    # Expected conflict handling
    # -----------------------------------------------------

    def expected_conflict(self, response, operation):
        """
        Treat known HTTP 409 business conflicts as successful
        test outcomes, while counting them separately.
        """

        if response.status_code in EXPECTED_CONFLICTS:
            EXPECTED_CONFLICT_COUNTS[operation] += 1
            response.success()
            return True

        return False

    # -----------------------------------------------------
    # Unexpected failure handling
    # -----------------------------------------------------

    def unexpected_response(self, response, operation):
        """Mark unexpected HTTP errors as Locust failures."""

        if response.status_code >= 400:
            response.failure(
                f"{operation}: unexpected HTTP "
                f"{response.status_code}"
            )

    # -----------------------------------------------------
    # Reservation time generation
    # -----------------------------------------------------

    def booking_window(self):
        """Generate reservation timestamps within the configured UTC date."""

        test_window_start = datetime.strptime(
            BOOKING_DATE,
            "%Y-%m-%d",
        ).replace(tzinfo=timezone.utc)

        start = test_window_start + timedelta(
            minutes=random.randint(0, 47) * 30
        )

        end = start + timedelta(
            minutes=BOOKING_WINDOW_MINUTES
        )

        return start.isoformat(), end.isoformat()

    # =====================================================
    # 40% - View station and charger availability
    # =====================================================

    @task(40)
    def view_station_availability(self):
        station_id = random.choice(STATION_IDS)

        with self.client.get(
            f"/api/station/stations/{station_id}/chargers",
            name="/api/station/stations/[id]/chargers",
            catch_response=True,
        ) as response:

            self.unexpected_response(
                response,
                "Station availability",
            )

    # =====================================================
    # 20% - Read reservation and queue status
    # =====================================================

    @task(10)
    def view_reservation_status(self):
        with self.client.get(
            "/api/reservation/reservations",
            params={
                "user_id": self.user_id,
                "limit": 20,
            },
            name="/api/reservation/reservations",
            catch_response=True,
        ) as response:

            self.unexpected_response(
                response,
                "Reservation status",
            )

    @task(10)
    def view_queue_status(self):
        station_id = random.choice(STATION_IDS)

        with self.client.get(
            f"/api/queue/queues/{station_id}",
            name="/api/queue/queues/[station_id]",
            catch_response=True,
        ) as response:

            self.unexpected_response(
                response,
                "Queue status",
            )

    # =====================================================
    # 15% - Create reservations
    # =====================================================

    @task(15)
    def create_reservation(self):
        station_id = random.choice(STATION_IDS)

        start_time, end_time = self.booking_window()

        payload = {
            "user_id": self.user_id,
            "station_id": station_id,
            "start_time": start_time,
            "end_time": end_time,
        }

        with self.client.post(
            "/api/reservation/reservations",
            json=payload,
            name="/api/reservation/reservations [POST]",
            catch_response=True,
        ) as response:

            if self.expected_conflict(
                response,
                "Reservation creation",
            ):
                return

            if response.status_code in (200, 201):
                try:
                    reservation = response.json()
                    reservation_id = reservation.get("reservation_id")

                    if reservation_id is not None:
                        self.created_reservations.append(
                            reservation_id
                        )

                except (ValueError, AttributeError):
                    response.failure(
                        "Invalid reservation response"
                    )
                    return

            self.unexpected_response(
                response,
                "Reservation creation",
            )

    # =====================================================
    # 15% - Join or leave charging queues
    # =====================================================

    @task(15)
    def manage_queue_membership(self):
        global QUEUE_LEAVE_ALREADY_ABSENT

        if self.active_queue_station is None:
            station_id = random.choice(STATION_IDS)

            with self.client.post(
                f"/api/queue/queues/{station_id}/join",
                json={"user_id": self.user_id},
                name="/api/queue/queues/[station_id]/join",
                catch_response=True,
            ) as response:

                if self.expected_conflict(
                    response,
                    "Queue join",
                ):
                    return

                if response.status_code == 201:
                    self.active_queue_station = station_id

                self.unexpected_response(
                    response,
                    "Queue join",
                )

        else:
            station_id = self.active_queue_station

            with self.client.delete(
                f"/api/queue/queues/{station_id}/leave",
                params={"user_id": self.user_id},
                name="/api/queue/queues/[station_id]/leave",
                catch_response=True,
            ) as response:

                if response.status_code == 404:
                    QUEUE_LEAVE_ALREADY_ABSENT += 1
                    response.success()
                    self.active_queue_station = None
                    return

                if response.status_code == 200:
                    self.active_queue_station = None

                self.unexpected_response(
                    response,
                    "Queue leave",
                )

    # =====================================================
    # 10% - Update charger and reservation status
    # =====================================================

    @task(5)
    def update_charger_status(self):
        charger_id = random.choice(CHARGER_IDS)

        status = random.choice([
            "available",
            "charging",
        ])

        payload = {"status": status}

        with self.client.patch(
            f"/api/station/chargers/{charger_id}/status",
            json=payload,
            name="/api/station/chargers/[id]/status",
            catch_response=True,
        ) as response:

            self.unexpected_response(
                response,
                "Charger status update",
            )

    @task(5)
    def update_reservation_status(self):
        if not self.created_reservations:
            return

        reservation_id = random.choice(
            self.created_reservations
        )

        new_status = random.choice([
            "cancelled",
            "completed",
        ])

        payload = {"status": new_status}

        with self.client.patch(
            f"/api/reservation/reservations/{reservation_id}/status",
            json=payload,
            name="/api/reservation/reservations/[id]/status",
            catch_response=True,
        ) as response:

            if self.expected_conflict(
                response,
                "Reservation status update",
            ):
                return

            if response.status_code == 200:
                if reservation_id in self.created_reservations:
                    self.created_reservations.remove(
                        reservation_id
                    )

            self.unexpected_response(
                response,
                "Reservation status update",
            )
