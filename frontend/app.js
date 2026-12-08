"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const node = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const state = {
    stations: [],
    availability: null,
    records: null,
    queues: [],
    history: [],
    assignedBooking: null,
    summary: [],
    summaryKnown: false,
    queueActionError: null,
    queueEligibility: null,
    userId: null,
    profile: null,
    selected: null,
    offset: 0,
    more: false,
    upcoming: null,
    busy: false,
    refreshing: false,
    revision: 0,
    automatic: false,
    window: null,
  };
  let pendingChange = null;
  let authMode = "login";
  const format = (value) =>
    new Date(value).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  const range = (a, b) => format(a) + " – " + format(b);
  const inputTime = (d) =>
    new Date(d.getTime() - d.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 16);
  function remember(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {}
  }
  function recalled(key) {
    try {
      return JSON.parse(localStorage.getItem(key));
    } catch {
      return null;
    }
  }
  function message(id, text = "", kind = "info") {
    const e = $(id);
    e.textContent = text;
    e.className = "message " + kind;
    e.hidden = !text;
  }
  function button(text, cls, action, key) {
    const b = node("button", "button " + cls, text);
    b.type = "button";
    b.disabled = state.busy;
    if (key) b.dataset.focusKey = key;
    b.addEventListener("click", action);
    return b;
  }
  async function api(service, path, options = {}) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    const writing = options.method && options.method !== "GET";
    try {
      const response = await fetch("/api/" + service + path, {
        ...options,
        headers: {
          Accept: "application/json",
          ...(writing ? { "X-ChargeFlow-Request": "1" } : {}),
          ...(options.body ? { "Content-Type": "application/json" } : {}),
          ...options.headers,
        },
        signal: controller.signal,
        cache: "no-store",
      });
      const data = await response.json();
      if (!response.ok) {
        if (
          response.status === 401 &&
          state.profile &&
          !path.startsWith("/auth/")
        )
          showSignedOut("Your session expired. Please log in again.");
        let detail = data.detail;
        if (Array.isArray(detail)) detail = detail.map((e) => e.msg).join(". ");
        const error = new Error(
          response.status >= 500
            ? "This service is temporarily unavailable."
            : typeof detail === "string"
              ? detail
              : "The request could not be completed.",
        );
        error.status = response.status;
        throw error;
      }
      return data;
    } catch (error) {
      if (!error.status)
        error.message =
          error.name === "AbortError"
            ? "The request timed out."
            : "Could not connect to the service.";
      if (writing && (!error.status || error.status >= 500))
        error.message +=
          " The change may have reached the backend. Check its outcome before submitting again.";
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }
  function readWindow() {
    const start = new Date($("start-time").value),
      end = new Date($("end-time").value);
    if (
      !Number.isFinite(+start) ||
      !Number.isFinite(+end) ||
      end <= start ||
      end - start > 28800000
    )
      throw new Error("Choose valid start and end times, up to 8 hours apart.");
    return { start_time: start.toISOString(), end_time: end.toISOString() };
  }
  const timeQuery = () => new URLSearchParams(state.window).toString();
  const stationName = (id) =>
    state.stations.find((s) => s.station_id === id)?.name || "Station #" + id;
  const charger = (id) =>
    state.availability?.chargers.find((c) => c.charger_id === id);
  const currentRequest = () =>
    state.queues.find((e) => e.user_id === state.userId);
  function controls() {
    const validDriver = Boolean(state.profile);
    let applied = false;
    try {
      applied = JSON.stringify(readWindow()) === JSON.stringify(state.window);
    } catch {}
    const selected = charger(Number($("reservation-charger").value));
    $("reserve-button").disabled =
      state.busy ||
      state.refreshing ||
      !validDriver ||
      !applied ||
      !selected?.available ||
      new Date(state.window?.start_time).getTime() < Date.now() - 60000;
    const active = currentRequest();
    $("join-button").disabled =
      state.busy ||
      state.refreshing ||
      !validDriver ||
      !state.selected ||
      !applied ||
      state.queueEligibility?.eligible !== true ||
      active?.status === "assigning" ||
      new Date(state.window?.end_time).getTime() <= Date.now();
    $("join-button").textContent =
      state.queueEligibility?.eligible === false
        ? "Already reserved for this time"
        : active?.status === "waiting"
          ? "Update requested time"
          : "Join waiting list";
    $("leave-button").disabled =
      state.busy || !validDriver || active?.status !== "waiting";
    document.querySelectorAll(".queue-leave-button").forEach((leave) => {
      leave.disabled =
        state.busy ||
        leave.dataset.queueStatus !== "waiting" ||
        leave.dataset.userId !== String(state.userId);
    });
    $("queue-station").disabled = state.busy || !state.stations.length;
    $("reservation-charger").disabled = state.busy || !state.availability;
    $("refresh-dashboard").disabled = state.busy || state.refreshing;
    $("apply-time").disabled = state.busy;
    $("load-more-bookings").disabled = state.busy || state.refreshing;
  }
  function renderStations() {
    const list = $("station-list");
    list.replaceChildren();
    if (!state.stations.length) {
      list.append(
        node("p", "empty-state", "No charging stations are available."),
      );
      return;
    }
    for (const station of state.stations) {
      const card =
        $("station-template").content.firstElementChild.cloneNode(true);
      card.dataset.stationId = station.station_id;
      card.setAttribute(
        "aria-pressed",
        String(station.station_id === state.selected),
      );
      card.querySelector(".station-name").textContent = station.name;
      card.querySelector(".station-location").textContent = station.location;
      const chargers = state.availability?.chargers.filter(
        (c) => c.station_id === station.station_id,
      );
      const free = chargers?.filter((c) => c.available).length;
      const badge = card.querySelector(".station-availability");
      badge.textContent = chargers
        ? free + " free for your time"
        : "Availability unknown";
      badge.classList.toggle("available", Boolean(free));
      badge.classList.toggle("reserved", chargers && !free);
      const waiting = state.summary.find(
        (s) => s.station_id === station.station_id,
      );
      card.querySelector(".station-waiting").textContent = waiting
        ? Number(waiting.waiting) + Number(waiting.assigning) + " waiting"
        : state.summaryKnown
          ? "0 waiting"
          : "Queue count unknown";
      card.querySelector(".station-count").textContent = chargers
        ? free + " of " + chargers.length + " chargers bookable"
        : "Booking data could not be loaded";
      const meter = card.querySelector("meter");
      meter.hidden = !chargers;
      meter.max = Math.max(1, chargers?.length || 1);
      meter.value = free || 0;
      card.addEventListener("click", () => selectStation(station.station_id));
      list.append(card);
    }
  }
  function renderChargers() {
    $("selected-station-title").textContent = state.selected
      ? stationName(state.selected)
      : "Choose a station";
    $("selected-station-location").textContent =
      state.stations.find((s) => s.station_id === state.selected)?.location ||
      "";
    const list = $("charger-list"),
      select = $("reservation-charger"),
      previous = select.value;
    list.replaceChildren();
    select.replaceChildren(new Option("Select a charger", ""));
    const chargers = state.availability?.chargers.filter(
      (c) => c.station_id === state.selected,
    );
    if (!chargers) {
      list.append(
        node(
          "p",
          "empty-state",
          "Booking availability is unknown. Refresh when the Reservation Service is available.",
        ),
      );
      controls();
      return;
    }
    for (const c of chargers) {
      const option = new Option(
        "Charger #" +
          c.charger_id +
          " · " +
          (c.available ? "Free" : "Unavailable for this time"),
        c.charger_id,
      );
      option.disabled = !c.available;
      select.append(option);
      const card = node("article", "charger-schedule");
      const heading = node("div", "charger-schedule-heading");
      heading.append(
        node("h4", "", "Charger #" + c.charger_id),
        node(
          "span",
          "badge " + (c.available ? "available" : "reserved"),
          c.available
            ? "Free for your time"
            : c.operational_status === "offline"
              ? "Offline"
              : "Booked / unavailable",
        ),
      );
      card.append(
        heading,
        node(
          "p",
          "equipment-label",
          "Equipment: " +
            c.operational_status +
            " · Now: " +
            (c.occupied_now
              ? "occupied"
              : c.operational_status === "available"
                ? "free"
                : c.operational_status),
        ),
      );
      const choose = button(
        "Choose charger #" + c.charger_id,
        "button-secondary charger-select",
        () => {
          select.value = String(c.charger_id);
          markCharger();
          $("reserve").scrollIntoView({ block: "start", behavior: "smooth" });
        },
        "charger-" + c.charger_id,
      );
      choose.dataset.chargerId = c.charger_id;
      choose.disabled = state.busy || !c.available;
      choose.setAttribute(
        "aria-pressed",
        String(previous === String(c.charger_id)),
      );
      card.append(choose);
      if (!c.available && c.next_slot) {
        card.append(
          node(
            "p",
            "help-text",
            "Next " +
              Math.round(
                (new Date(state.window.end_time) -
                  new Date(state.window.start_time)) /
                  60000,
              ) +
              "-minute window: " +
              range(c.next_slot.start_time, c.next_slot.end_time),
          ),
        );
        card.append(
          button(
            "Use next free time",
            "button-text",
            () =>
              setWindow(
                new Date(c.next_slot.start_time),
                new Date(c.next_slot.end_time),
              ),
            "next-" + c.charger_id,
          ),
        );
      } else if (!c.available && !c.next_slot)
        card.append(
          node(
            "p",
            "help-text",
            "No matching window found in the next 48 hours, or equipment is unavailable.",
          ),
        );
      const details = node("details", "charger-calendar");
      details.append(node("summary", "", "See free & booked times"));
      const schedule = node("ol", "schedule-list");
      let cursor = +new Date(state.window.start_time);
      const end = +new Date(state.availability.schedule_end);
      for (const b of c.bookings) {
        const a = Math.max(cursor, +new Date(b.start_time)),
          finish = Math.min(end, +new Date(b.end_time));
        if (a > cursor)
          schedule.append(
            node(
              "li",
              "schedule-free",
              (["offline", "reserved"].includes(c.operational_status)
                ? "Unbooked, equipment unavailable · "
                : "Free · ") + range(cursor, a),
            ),
          );
        if (finish > cursor)
          schedule.append(
            node(
              "li",
              "schedule-booked",
              "Booked · " +
                range(Math.max(+new Date(b.start_time), cursor), finish),
            ),
          );
        cursor = Math.max(cursor, finish);
      }
      if (cursor < end)
        schedule.append(
          node(
            "li",
            "schedule-free",
            (["offline", "reserved"].includes(c.operational_status)
              ? "Unbooked, equipment unavailable · "
              : "Free · ") + range(cursor, end),
          ),
        );
      details.append(schedule);
      card.append(details);
      list.append(card);
    }
    if (previous && [...select.options].some((o) => o.value === previous))
      select.value = previous;
    else
      select.value =
        [...select.options].find((o) => o.value && !o.disabled)?.value || "";
    markCharger();
  }
  function markCharger() {
    document
      .querySelectorAll(".charger-select")
      .forEach((e) =>
        e.setAttribute(
          "aria-pressed",
          String(e.dataset.chargerId === $("reservation-charger").value),
        ),
      );
    controls();
  }
  function renderBookings() {
    const list = $("my-reservations");
    list.replaceChildren();
    if (state.records === null) {
      list.append(
        node(
          "p",
          "empty-state",
          "Reservation records could not be loaded. Their status is unknown.",
        ),
      );
      return;
    }
    if (!state.records.length)
      list.append(
        node(
          "p",
          "empty-state",
          "No reservations in this view. Choose a free charger to make your first booking.",
        ),
      );
    for (const r of state.records) {
      const c = charger(r.charger_id);
      const active =
        r.status === "confirmed" && new Date(r.end_time) > new Date();
      const inProgress = active && new Date(r.start_time) <= new Date();
      const label =
        r.status === "confirmed"
          ? active
            ? inProgress
              ? "Charging window active"
              : "Upcoming"
            : "Time ended"
          : r.status[0].toUpperCase() + r.status.slice(1);
      const row = node("article", "reservation-card");
      row.dataset.reservationId = r.reservation_id;
      const text = node("div");
      text.append(
        node("span", "small-label", "RESERVATION #" + r.reservation_id),
        node(
          "h3",
          "",
          "Charger #" +
            r.charger_id +
            (c ? " · " + stationName(c.station_id) : ""),
        ),
        node("p", "booking-time", range(r.start_time, r.end_time)),
      );
      const actions = node("div", "reservation-actions");
      actions.append(
        node("span", "badge " + (active ? "available" : ""), label),
      );
      if (active) {
        actions.append(
          button(
            "View booked time",
            "button-secondary",
            async () => {
              if (c) {
                state.selected = c.station_id;
                $("queue-station").value = c.station_id;
              }
              await setWindow(new Date(r.start_time), new Date(r.end_time));
              $("stations").scrollIntoView({
                block: "start",
                behavior: "smooth",
              });
            },
            "view-" + r.reservation_id,
          ),
          button(
            "Cancel reservation",
            "button-secondary",
            () => openChange(r, "cancelled"),
            "cancel-" + r.reservation_id,
          ),
        );
        if (inProgress)
          actions.append(
            button(
              "Finish charging",
              "button-text",
              () => openChange(r, "completed"),
              "complete-" + r.reservation_id,
            ),
          );
      }
      row.append(text, actions);
      list.append(row);
    }
    $("load-more-bookings").hidden = !state.more;
  }
  function renderQueue() {
    const active = currentRequest(),
      recent = state.history[0];
    $("queue-eligibility").textContent =
      state.queueEligibility?.eligible === false
        ? "You already have a confirmed reservation at this station that overlaps your selected time. Choose another time or cancel that reservation before joining."
        : state.queueEligibility?.eligible === true
          ? "No existing reservation prevents you from joining for this time."
          : "Queue eligibility could not be verified. Refresh to check before joining.";
    $("automation-status").textContent = !state.summaryKnown
      ? "Automatic assignment status is unavailable. Refresh to check."
      : state.automatic
        ? "Automatic assignment is on. Your timed request keeps running even when you close this page."
        : "Automatic assignment is paused on this backend. Requests remain waiting until it is enabled.";
    $("queue-summary").textContent = state.queues.length
      ? state.queues.length +
        " driver" +
        (state.queues.length === 1 ? "" : "s") +
        " waiting or being assigned."
      : "No one is waiting at this station.";
    const list = $("queue-list");
    list.replaceChildren();
    for (const e of state.queues) {
      const row = node("li"),
        copy = node("div");
      row.dataset.queueId = e.queue_id;
      copy.append(
        node(
          "strong",
          "",
          (e.user_name || "Driver #" + e.user_id) +
            (e.user_id === state.userId ? " · You" : ""),
        ),
        node(
          "p",
          "help-text",
          e.requested_start_time
            ? range(e.requested_start_time, e.requested_end_time)
            : "Choose a time to enable automatic assignment",
        ),
      );
      const actions = node("div", "queue-entry-actions");
      const leave = button(
        "Leave queue",
        "button-secondary queue-leave-button",
        (event) => changeQueue("leave", event, e),
        "leave-queue-" + e.queue_id,
      );
      leave.dataset.queueStatus = e.status;
      leave.dataset.userId = e.user_id;
      leave.setAttribute("aria-label", "Leave queue for driver #" + e.user_id);
      if (e.status !== "waiting")
        leave.title =
          "Assignment is in progress. Manage the resulting booking in My reservations.";
      else if (e.user_id !== state.userId)
        leave.title = "Only this driver can leave their queue.";
      actions.append(
        node(
          "span",
          "badge",
          e.status === "assigning" ? "Assigning" : "Waiting",
        ),
        leave,
      );
      row.append(node("span", "queue-position", e.position), copy, actions);
      list.append(row);
    }
    let text = "No active waiting request at this station.";
    if (active)
      text =
        active.status === "assigning"
          ? "Assigning your charger… Reservation Service is confirming the booking."
          : !active.requested_start_time
            ? "You are #" +
              active.position +
              ". Choose a time above and update your request to enable automatic assignment."
            : "You are #" +
              active.position +
              ". Waiting for a compatible charger for " +
              range(active.requested_start_time, active.requested_end_time) +
              ".";
    else if (recent?.status === "assigned") {
      const booking = state.assignedBooking;
      text =
        "Your request received reservation #" + recent.reservation_id + ". ";
      if (!booking)
        text +=
          "Its current booking status is unavailable. Check My reservations.";
      else if (booking.status !== "confirmed")
        text += "That booking is now " + booking.status + ".";
      else if (+new Date(booking.end_time) <= Date.now())
        text += "That booking's time has ended.";
      else
        text +=
          "Assigned charger #" +
          booking.charger_id +
          " · " +
          range(booking.start_time, booking.end_time) +
          ". See My reservations to manage it.";
    } else if (recent?.status === "expired")
      text =
        "Your requested time ended before a charger was assigned. Choose a new time to join again.";
    else if (recent?.status === "cancelled")
      text = recent.last_assignment_error?.startsWith(
        "You already have a confirmed reservation",
      )
        ? "This queue request was removed because you already have a confirmed reservation for its time."
        : "You left this waiting list. You can join again for another time.";
    $("my-queue-status").textContent = text;
    const history = $("queue-history-list");
    history.replaceChildren();
    if (!state.history.length)
      history.append(
        node(
          "p",
          "help-text",
          "No queue activity for this driver at this station.",
        ),
      );
    for (const e of state.history)
      history.append(
        node(
          "p",
          "history-entry",
          "Request #" +
            e.queue_id +
            " · " +
            e.status +
            (e.reservation_id ? " · reservation #" + e.reservation_id : "") +
            (e.assigned_at ? " · assigned " + format(e.assigned_at) : "") +
            (e.requested_start_time
              ? " · " + range(e.requested_start_time, e.requested_end_time)
              : ""),
        ),
      );
    controls();
  }
  function render() {
    const focused = document.activeElement?.dataset.focusKey;
    $("total-stations").textContent =
      state.stations.length || (state.loadedStations ? "0" : "—");
    $("total-chargers").textContent = state.availability
      ? state.availability.chargers.length
      : "—";
    $("available-chargers").textContent = state.availability
      ? state.availability.chargers.filter((c) => c.available).length
      : "—";
    $("my-booking-count").textContent =
      state.upcoming === null ? "—" : state.upcoming;
    const label = range(state.window.start_time, state.window.end_time);
    $("window-label").textContent = "Viewing " + label;
    $("reservation-window").textContent = label;
    $("queue-window").textContent = "Requested time: " + label;
    $("reservation-station").textContent = state.selected
      ? "At " + stationName(state.selected)
      : "Select a station";
    $("booker-label").textContent = state.profile
      ? "Booking for " + state.profile.name + " · driver #" + state.userId
      : "Log in to manage your bookings.";
    renderStations();
    renderChargers();
    renderBookings();
    renderQueue();
    $("stats").setAttribute("aria-busy", "false");
    if (focused)
      document
        .querySelector('[data-focus-key="' + focused + '"]')
        ?.focus({ preventScroll: true });
  }
  async function refresh(full = false, append = false) {
    if (state.busy || !state.profile) return;
    const revision = ++state.revision;
    state.refreshing = true;
    controls();
    try {
      if (full || !state.loadedStations) {
        const s = await api("station", "/stations");
        if (revision !== state.revision) return;
        state.stations = s.stations;
        state.loadedStations = true;
        if (!state.stations.some((x) => x.station_id === state.selected))
          state.selected = state.stations[0]?.station_id ?? null;
        $("queue-station").replaceChildren(
          ...state.stations.map((s) => new Option(s.name, s.station_id)),
        );
        $("queue-station").value = state.selected || "";
      }
      const filter = $("reservation-filter").value,
        params = new URLSearchParams({
          user_id: state.userId,
          limit: 50,
          offset: append ? state.offset : 0,
          include_counts: "true",
        });
      params.set("order", "recent");
      if (filter !== "all")
        params.set("status", filter === "upcoming" ? "confirmed" : filter);
      if (filter === "upcoming") {
        params.set("end_after", new Date().toISOString());
        params.set("order", "asc");
      }
      const requests = [
        api("reservation", "/availability?" + timeQuery()),
        api("reservation", "/reservations?" + params),
        api("queue", "/queue-summary"),
      ];
      if (state.selected)
        requests.push(
          api("queue", "/queues/" + state.selected),
          api(
            "queue",
            "/queues/" + state.selected + "/history?user_id=" + state.userId,
          ),
          api(
            "reservation",
            "/queue-eligibility?" +
              timeQuery() +
              "&station_id=" +
              state.selected +
              "&user_id=" +
              state.userId,
          ),
        );
      const results = await Promise.allSettled(requests);
      if (revision !== state.revision) return;
      const [a, b, s, q, h, eligibility] = results;
      state.queueEligibility =
        eligibility?.status === "fulfilled" ? eligibility.value : null;
      state.availability = a.status === "fulfilled" ? a.value : null;
      if (b.status === "fulfilled") {
        state.records = append
          ? [...(state.records || []), ...b.value.reservations]
          : b.value.reservations;
        state.more = Boolean(b.value.has_more);
        state.upcoming = b.value.upcoming_count ?? null;
        state.offset = state.records.length;
        if ($("bookings-message").classList.contains("error"))
          message("bookings-message");
      } else {
        state.records = null;
        state.more = false;
        state.upcoming = null;
        message("bookings-message", b.reason.message, "error");
      }
      state.summary = s.status === "fulfilled" ? s.value.stations : [];
      state.summaryKnown = s.status === "fulfilled";
      state.automatic =
        s.status === "fulfilled" && s.value.automatic_assignment;
      state.queues = q?.status === "fulfilled" ? q.value.queue : [];
      state.history = h?.status === "fulfilled" ? h.value.entries : [];
      state.assignedBooking = null;
      const assigned = state.history[0];
      if (assigned?.status === "assigned") {
        state.assignedBooking =
          state.records?.find(
            (r) => r.reservation_id === assigned.reservation_id,
          ) || null;
        if (!state.assignedBooking) {
          try {
            state.assignedBooking = await api(
              "reservation",
              "/reservations/" + assigned.reservation_id,
            );
          } catch {}
          if (revision !== state.revision) return;
        }
      }
      if (q?.status === "rejected" || h?.status === "rejected") {
        message(
          "queue-message",
          "Queue status is unavailable. Your position is unknown.",
          "error",
        );
      } else if (state.queueActionError)
        message("queue-message", state.queueActionError, "error");
      else if ($("queue-message").classList.contains("error"))
        message("queue-message");
      message(
        "dashboard-message",
        !state.availability
          ? "Booking availability is unknown. " + a.reason.message
          : "",
      );
      render();
      if (q?.status === "rejected") {
        $("queue-summary").textContent =
          "Queue information unavailable; this does not mean the queue is empty.";
        $("my-queue-status").textContent =
          "Your request status is unknown. Refresh to check.";
      }
      if (
        q?.status !== "rejected" &&
        h?.status === "rejected" &&
        !currentRequest()
      )
        $("my-queue-status").textContent =
          "Your request history is unavailable. Refresh to check any assignment.";
      $("updated-at").textContent =
        "Updated " + new Date().toLocaleTimeString();
    } catch (error) {
      message("dashboard-message", error.message, "error");
    } finally {
      if (revision === state.revision) {
        state.refreshing = false;
        controls();
      }
    }
  }
  function setAuthMode(mode) {
    if (state.busy) return;
    authMode = mode;
    const signup = mode === "signup";
    $("auth-name-field").hidden = !signup;
    $("auth-confirm-field").hidden = !signup;
    $("password-help").hidden = !signup;
    $("auth-name").required = signup;
    $("auth-confirm-password").required = signup;
    $("auth-password").minLength = signup ? 12 : 1;
    $("auth-password").autocomplete = signup
      ? "new-password"
      : "current-password";
    $("auth-title").textContent = signup
      ? "Create your ChargeFlow account."
      : "Log in to plan your next charge.";
    $("auth-submit").textContent = signup ? "Create account" : "Log in";
    for (const [id, selected] of [
      ["login-tab", !signup],
      ["signup-tab", signup],
    ]) {
      $(id).setAttribute("aria-pressed", String(selected));
      $(id).className =
        "button " + (selected ? "button-primary" : "button-secondary");
    }
    message("auth-message");
  }
  function showSignedOut(text = "") {
    state.revision++;
    state.profile = null;
    state.userId = null;
    state.records = null;
    state.queues = [];
    state.history = [];
    state.assignedBooking = null;
    state.upcoming = null;
    state.queueActionError = null;
    state.queueEligibility = null;
    state.busy = false;
    state.refreshing = false;
    state.more = false;
    state.offset = 0;
    $("workspace").hidden = true;
    $("auth-panel").hidden = false;
    $("my-reservations").replaceChildren();
    $("queue-list").replaceChildren();
    $("queue-history-list").replaceChildren();
    $("driver-name").textContent = "";
    $("account-email").textContent = "";
    $("booking-dialog").close();
    pendingChange = null;
    remember("chargeflow-pending-booking", null);
    setAuthMode("login");
    if (text) message("auth-message", text, "error");
    controls();
  }
  async function signedIn(profile) {
    state.profile = profile;
    state.userId = profile.user_id;
    state.queueActionError = null;
    state.queueEligibility = null;
    state.offset = 0;
    state.records = null;
    state.history = [];
    state.queues = [];
    $("reservation-filter").value = "upcoming";
    $("driver-name").textContent = profile.name;
    $("account-email").textContent = profile.email;
    $("workspace").hidden = false;
    $("auth-panel").hidden = true;
    $("auth-password").value = "";
    $("auth-confirm-password").value = "";
    message("queue-message");
    message("reservation-message");
    message("bookings-message");
    await refresh(!state.loadedStations);
  }
  async function loadSession() {
    const revision = state.revision;
    try {
      const profile = await api("reservation", "/auth/me");
      if (revision === state.revision) await signedIn(profile);
    } catch (error) {
      if (revision === state.revision)
        showSignedOut(error.status === 401 ? "" : error.message);
    }
  }
  async function submitAuth(event) {
    event.preventDefault();
    if (state.busy || !$("auth-form").reportValidity()) return;
    if (
      authMode === "signup" &&
      $("auth-password").value !== $("auth-confirm-password").value
    ) {
      message("auth-message", "Passwords do not match.", "error");
      return;
    }
    state.busy = true;
    $("auth-submit").disabled = true;
    state.revision++;
    message(
      "auth-message",
      authMode === "signup" ? "Creating your account…" : "Logging in…",
    );
    const payload = {
      email: $("auth-email").value.trim(),
      password: $("auth-password").value,
    };
    if (authMode === "signup") payload.name = $("auth-name").value.trim();
    try {
      const profile = await api("reservation", "/auth/" + authMode, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.busy = false;
      await signedIn(profile);
    } catch (error) {
      message("auth-message", error.message, "error");
    } finally {
      state.busy = false;
      $("auth-submit").disabled = false;
    }
  }
  async function logout() {
    if (state.busy) return;
    state.busy = true;
    $("logout-button").disabled = true;
    controls();
    try {
      await api("reservation", "/auth/logout", { method: "POST" });
      showSignedOut();
      message("auth-message", "You have logged out.", "success");
    } catch (error) {
      message(
        "dashboard-message",
        "Could not log out. " + error.message,
        "error",
      );
    } finally {
      state.busy = false;
      $("logout-button").disabled = false;
      controls();
    }
  }
  async function selectStation(id) {
    if (state.busy) return;
    state.selected = id;
    $("reservation-charger").value = "";
    $("queue-station").value = id;
    await refresh();
  }
  async function applyWindow(event) {
    event?.preventDefault();
    try {
      state.window = readWindow();
      state.offset = 0;
      await refresh();
    } catch (error) {
      message("dashboard-message", error.message, "error");
      controls();
    }
  }
  async function setWindow(start, end) {
    $("start-time").value = inputTime(start);
    $("end-time").value = inputTime(end);
    await applyWindow();
  }
  async function reserve(event) {
    event.preventDefault();
    if ($("reserve-button").disabled || state.busy) return;
    const payload = {
      user_id: state.userId,
      charger_id: Number($("reservation-charger").value),
      ...state.window,
    };
    const fingerprint = JSON.stringify(payload);
    let pending = recalled("chargeflow-pending-booking");
    if (!pending || pending.fingerprint !== fingerprint)
      pending = { fingerprint, key: crypto.randomUUID() };
    remember("chargeflow-pending-booking", pending);
    state.busy = true;
    controls();
    $("reserve-button").textContent = "Confirming…";
    try {
      const result = await api("reservation", "/reservations", {
        method: "POST",
        headers: { "Idempotency-Key": pending.key },
        body: JSON.stringify(payload),
      });
      remember("chargeflow-pending-booking", null);
      $("reservation-filter").value = "upcoming";
      message(
        "reservation-message",
        "Reservation #" +
          result.reservation_id +
          " confirmed. Charger #" +
          result.charger_id +
          " · " +
          range(result.start_time, result.end_time) +
          ". Manage it in My reservations.",
        "success",
      );
    } catch (error) {
      if (error.status && error.status < 500)
        remember("chargeflow-pending-booking", null);
      message("reservation-message", error.message, "error");
    } finally {
      state.busy = false;
      $("reserve-button").textContent = "Confirm reservation";
      await refresh();
    }
  }
  async function changeQueue(action, event, targetEntry = null) {
    event?.preventDefault();
    const rowLeave = action === "leave" && targetEntry !== null;
    if (
      state.busy ||
      !state.profile ||
      (rowLeave &&
        (targetEntry.status !== "waiting" ||
          targetEntry.user_id !== state.userId))
    )
      return;
    const active = currentRequest();
    if (action === "join" && state.queueEligibility?.eligible !== true) {
      message(
        "queue-message",
        state.queueEligibility?.reason ||
          "Could not verify queue eligibility. Refresh before joining.",
        "error",
      );
      return;
    }
    const update = action === "join" && active?.status === "waiting";
    const userId = rowLeave ? targetEntry.user_id : state.userId;
    const stationId = rowLeave ? targetEntry.station_id : state.selected;
    state.queueActionError = null;
    let actionError = null;
    state.busy = true;
    controls();
    try {
      const path =
        "/queues/" +
        stationId +
        (action === "leave"
          ? "/leave?user_id=" + userId
          : update
            ? "/request"
            : "/join");
      await api("queue", path, {
        method: action === "leave" ? "DELETE" : update ? "PATCH" : "POST",
        ...(action === "leave"
          ? {}
          : {
              body: JSON.stringify({ user_id: state.userId, ...state.window }),
            }),
      });
      message(
        "queue-message",
        action === "leave"
          ? rowLeave && userId !== state.userId
            ? "Driver #" + userId + " left the waiting list."
            : "You left the waiting list."
          : update
            ? "Your requested time was updated."
            : "Request received. Automatic assignment will check for a compatible charger.",
        "success",
      );
    } catch (error) {
      actionError = error.message;
    } finally {
      state.queueActionError = actionError;
      state.busy = false;
      await refresh();
      if (actionError) message("queue-message", actionError, "error");
    }
  }
  function openChange(reservation, status) {
    pendingChange = { reservation, status };
    $("dialog-title").textContent =
      status === "cancelled"
        ? "Cancel this reservation?"
        : "Finish this charging session?";
    $("dialog-copy").textContent =
      "Reservation #" +
      reservation.reservation_id +
      ", charger #" +
      reservation.charger_id +
      " · " +
      range(reservation.start_time, reservation.end_time);
    $("confirm-booking-change").textContent =
      status === "cancelled" ? "Confirm cancellation" : "Finish charging";
    $("booking-dialog").showModal();
  }
  async function confirmChange() {
    if (!pendingChange || state.busy) return;
    const { reservation, status } = pendingChange;
    state.busy = true;
    controls();
    $("confirm-booking-change").disabled = true;
    try {
      await api(
        "reservation",
        "/reservations/" +
          reservation.reservation_id +
          (status === "completed" ? "/status" : ""),
        {
          method: status === "completed" ? "PATCH" : "DELETE",
          ...(status === "completed"
            ? { body: JSON.stringify({ status }) }
            : {}),
        },
      );
      $("booking-dialog").close();
      pendingChange = null;
      message(
        "bookings-message",
        "Reservation #" +
          reservation.reservation_id +
          " " +
          status +
          ". Compatible waiting requests will be checked automatically.",
        "success",
      );
      $("reservation-filter").value = status;
    } catch (error) {
      $("booking-dialog").close();
      message("reservation-message", error.message, "error");
    } finally {
      state.busy = false;
      $("confirm-booking-change").disabled = false;
      await refresh();
    }
  }
  $("auth-form").addEventListener("submit", submitAuth);
  $("login-tab").addEventListener("click", () => setAuthMode("login"));
  $("signup-tab").addEventListener("click", () => setAuthMode("signup"));
  $("logout-button").addEventListener("click", logout);
  $("availability-form").addEventListener("submit", applyWindow);
  for (const id of ["start-time", "end-time"]) {
    $(id).addEventListener("input", controls);
    $(id).addEventListener("change", () => {
      try {
        readWindow();
        applyWindow();
      } catch {}
    });
  }
  $("now-window").addEventListener("click", () => {
    const start = new Date(Math.ceil(Date.now() / 60000) * 60000);
    setWindow(start, new Date(+start + 3600000));
  });
  $("reservation-form").addEventListener("submit", reserve);
  $("reservation-charger").addEventListener("change", markCharger);
  $("queue-form").addEventListener("submit", (e) => changeQueue("join", e));
  $("leave-button").addEventListener("click", () => changeQueue("leave"));
  for (const id of ["refresh-queue", "check-queue-button"])
    $(id).addEventListener("click", () => refresh());
  $("queue-station").addEventListener("change", () =>
    selectStation(Number($("queue-station").value)),
  );
  $("refresh-dashboard").addEventListener("click", () => refresh(true));
  $("reservation-filter").addEventListener("change", () => {
    state.offset = 0;
    refresh();
  });
  $("load-more-bookings").addEventListener("click", () => refresh(false, true));
  $("dismiss-booking-change").addEventListener("click", () =>
    $("booking-dialog").close(),
  );
  $("confirm-booking-change").addEventListener("click", confirmChange);
  const start = new Date(Math.ceil((Date.now() + 900000) / 900000) * 900000);
  $("start-time").value = inputTime(start);
  $("end-time").value = inputTime(new Date(+start + 3600000));
  state.window = readWindow();
  loadSession();
  setInterval(() => {
    if (
      !state.busy &&
      !state.refreshing &&
      !$("booking-dialog").open &&
      document.visibilityState === "visible" &&
      !document.activeElement?.matches("input")
    )
      refresh();
  }, 5000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !state.busy) refresh();
  });
})();
