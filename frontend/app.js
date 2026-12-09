"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const state = { stations: [], chargers: new Map(), selected: null, loading: false, reserving: false, queueBusy: false };
  const statusLabels = { available: "Available", reserved: "Reserved", charging: "Charging", offline: "Offline" };

  class ApiError extends Error {
    constructor(message, status = 0) { super(message); this.status = status; }
  }

  function message(id, text = "", kind = "info") {
    const target = $(id);
    target.textContent = text;
    target.className = `message ${kind}`;
    target.hidden = !text;
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function detailText(detail) {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((item) => item.msg || "Invalid request").join(". ");
    return "The service rejected this request.";
  }

  async function api(service, path, options = {}) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    const writing = Boolean(options.method && options.method !== "GET");
    try {
      const response = await fetch(`/api/${service}${path}`, {
        ...options,
        headers: { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}) },
        signal: controller.signal,
        cache: "no-store",
      });
      let data;
      try { data = await response.json(); }
      catch { throw new ApiError("The service returned an unreadable response.", response.status || 502); }
      if (!response.ok) {
        if (response.status >= 500) throw new ApiError("This service is temporarily unavailable.", response.status);
        if ([404, 405, 501].includes(response.status) && ["Not Found", "Method Not Allowed"].includes(data.detail)) {
          throw new ApiError("This feature is not available on the deployed backend.", response.status);
        }
        throw new ApiError(detailText(data.detail), response.status);
      }
      return data;
    } catch (error) {
      let failure = error;
      if (!(error instanceof ApiError)) {
        failure = new ApiError(error.name === "AbortError" ? "The request timed out." : "Could not connect to the service.");
      }
      if (writing && (!failure.status || failure.status >= 500 || (failure.status >= 200 && failure.status < 300))) {
        failure.message += " The change may have reached the backend. Check its outcome before submitting again.";
      }
      throw failure;
    } finally { clearTimeout(timeout); }
  }

  function updateStats() {
    $("total-stations").textContent = state.stations.length;
    const complete = state.stations.every((station) => Array.isArray(state.chargers.get(station.station_id)?.items));
    const chargers = complete ? state.stations.flatMap((station) => state.chargers.get(station.station_id).items) : [];
    $("total-chargers").textContent = complete ? chargers.length : "—";
    $("available-chargers").textContent = complete ? chargers.filter((charger) => charger.status === "available").length : "—";
    $("chargers-caption").textContent = complete ? "Across all stations" : "Waiting for complete station data";
  }

  function renderStations() {
    const list = $("station-list");
    list.replaceChildren();
    if (!state.stations.length) {
      list.append(element("p", "empty-state", "No charging stations have been added yet."));
      return;
    }
    for (const station of state.stations) {
      const card = $("station-template").content.firstElementChild.cloneNode(true);
      card.dataset.stationId = station.station_id;
      card.setAttribute("aria-pressed", String(station.station_id === state.selected));
      card.querySelector(".station-name").textContent = station.name;
      card.querySelector(".station-location").textContent = station.location;
      const data = state.chargers.get(station.station_id);
      const badge = card.querySelector(".station-availability");
      if (data?.items) {
        const count = data.items.filter((charger) => charger.status === "available").length;
        badge.textContent = count ? `${count} available` : "None available";
        badge.classList.toggle("available", count > 0);
        card.querySelector(".station-count").textContent = `${count} of ${data.items.length} chargers available`;
        const meter = card.querySelector("meter");
        meter.max = Math.max(1, data.items.length);
        meter.value = count;
        meter.setAttribute("aria-label", `${count} of ${data.items.length} chargers available`);
      } else {
        badge.textContent = data?.error ? "Unavailable" : "Loading…";
        badge.classList.toggle("error", Boolean(data?.error));
        card.querySelector(".station-count").textContent = data?.error ? "Charger data could not be loaded" : "Loading chargers…";
        card.querySelector("meter").hidden = true;
      }
      card.addEventListener("click", () => selectStation(station.station_id));
      list.append(card);
    }
  }

  function renderChargers() {
    const station = state.stations.find((item) => item.station_id === state.selected);
    const data = state.chargers.get(state.selected);
    const list = $("charger-list");
    const select = $("reservation-charger");
    const previous = select.value;
    list.replaceChildren();
    select.replaceChildren(new Option("Select a charger", ""));
    select.disabled = !data?.items?.some((charger) => charger.status !== "offline") || state.reserving;
    $("reserve-button").disabled = select.disabled || state.loading;
    $("selected-station-title").textContent = station?.name || "Choose a station";
    $("selected-station-location").textContent = station?.location || "Select a station to explore its chargers.";
    $("reservation-station").textContent = station ? `At ${station.name}` : "No station selected";
    if (!station || !data?.items) {
      list.append(element("p", "empty-state", data?.error || (station ? "Loading charger status…" : "Chargers will appear here.")));
      return;
    }
    if (!data.items.length) list.append(element("p", "empty-state", "This station has no chargers yet."));
    for (const charger of data.items) {
      const label = statusLabels[charger.status] || "Unknown";
      const option = new Option(`Charger #${charger.charger_id} · ${label}`, charger.charger_id);
      option.disabled = charger.status === "offline" || !statusLabels[charger.status];
      select.append(option);
      const card = element("button", "charger-card");
      card.type = "button";
      card.disabled = option.disabled || state.reserving;
      card.dataset.chargerId = charger.charger_id;
      card.append(element("span", "charger-name", `Charger #${charger.charger_id}`), element("span", `badge ${statusLabels[charger.status] ? charger.status : ""}`, label));
      card.addEventListener("click", () => {
        select.value = String(charger.charger_id);
        markSelectedCharger();
        $("reserve").scrollIntoView({ block: "start" });
        $("reservation-user").focus({ preventScroll: true });
      });
      list.append(card);
    }
    if ([...select.options].some((option) => option.value === previous && !option.disabled)) select.value = previous;
    if (!select.value) select.value = [...select.options].find((option) => option.value && !option.disabled)?.value || "";
    markSelectedCharger();
  }

  function markSelectedCharger() {
    document.querySelectorAll(".charger-card").forEach((card) => {
      card.setAttribute("aria-pressed", String(card.dataset.chargerId === $("reservation-charger").value));
    });
  }

  function selectStation(id) {
    if (state.reserving) return;
    const changed = state.selected !== id;
    state.selected = id;
    if (changed) $("reservation-charger").value = "";
    // Preserve the focused station button while updating its selection state.
    document.querySelectorAll(".station-card").forEach((card) => card.setAttribute("aria-pressed", String(Number(card.dataset.stationId) === id)));
    renderChargers();
    if (!state.queueBusy && $("queue-station").value !== String(id)) {
      $("queue-station").value = String(id);
      message("queue-message");
      loadQueue();
    }
  }

  function setQueueBusy(busy) {
    state.queueBusy = busy;
    for (const id of ["queue-station", "queue-user", "join-button", "check-queue-button", "leave-button", "refresh-queue"]) {
      $(id).disabled = busy || !state.stations.length || state.loading;
    }
    $("queue-form").setAttribute("aria-busy", String(busy));
  }

  async function loadDashboard() {
    if (state.loading || state.reserving || state.queueBusy) return;
    state.loading = true;
    $("refresh-dashboard").disabled = true;
    $("reserve-button").disabled = true;
    $("reservation-charger").disabled = true;
    setQueueBusy(false);
    $("stats").setAttribute("aria-busy", "true");
    $("station-list").setAttribute("aria-busy", "true");
    $("updated-at").textContent = "Updating station information…";
    for (const id of ["total-stations", "total-chargers", "available-chargers"]) $(id).textContent = "—";
    message("dashboard-message");
    state.chargers.clear();
    try {
      const data = await api("station", "/stations");
      if (!Array.isArray(data.stations) || data.stations.some((station) => !Number.isInteger(station.station_id) || typeof station.name !== "string" || typeof station.location !== "string")) {
        throw new Error("The station response did not match the expected format.");
      }
      state.stations = data.stations;
      if (!state.stations.some((station) => station.station_id === state.selected)) state.selected = state.stations[0]?.station_id ?? null;
      const queueStation = $("queue-station").value;
      $("queue-station").replaceChildren(...state.stations.map((station) => new Option(station.name, station.station_id)));
      if (state.stations.some((station) => String(station.station_id) === queueStation)) $("queue-station").value = queueStation;
      else if (state.selected) $("queue-station").value = String(state.selected);
      renderStations();
      renderChargers();
      updateStats();
      const pending = [...state.stations];
      // Limit parallel requests so a refresh does not flood the Station Service.
      await Promise.all(Array.from({ length: Math.min(4, pending.length) }, async () => {
        while (pending.length) {
          const station = pending.shift();
          try {
            const result = await api("station", `/stations/${station.station_id}/chargers`);
            if (!Array.isArray(result.chargers) || result.chargers.some((charger) => !Number.isInteger(charger.charger_id) || typeof charger.status !== "string")) throw new Error("Invalid charger information.");
            state.chargers.set(station.station_id, { items: result.chargers });
          } catch (error) { state.chargers.set(station.station_id, { error: error.message }); }
        }
      }));
      const failed = [...state.chargers.values()].filter((data) => data.error).length;
      if (failed) message("dashboard-message", `Charger information could not be loaded for ${failed} station${failed === 1 ? "" : "s"}. Totals are unknown. Use Refresh availability to try again.`, "error");
      $("updated-at").textContent = `${failed ? "Partially updated" : "Updated"} ${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })} · refresh for latest`;
    } catch (error) {
      state.stations = [];
      state.selected = null;
      $("station-list").replaceChildren(element("p", "empty-state", "Station information is unavailable. Try Refresh availability."));
      $("queue-station").replaceChildren(new Option("Stations unavailable", ""));
      $("queue-summary").textContent = "Queue unavailable until station information loads.";
      $("queue-list").replaceChildren();
      $("updated-at").textContent = "Could not update";
      message("dashboard-message", error.message, "error");
    } finally {
      state.loading = false;
      $("refresh-dashboard").disabled = false;
      $("stats").setAttribute("aria-busy", "false");
      $("station-list").setAttribute("aria-busy", "false");
      if (state.stations.length) { renderStations(); updateStats(); }
      renderChargers();
      setQueueBusy(false);
    }
    if (state.stations.length) await loadQueue();
  }

  function positiveId(id) {
    const value = Number($(id).value);
    if (!Number.isSafeInteger(value) || value < 1) throw new Error("Enter a positive whole-number user or charger ID.");
    return value;
  }

  async function reserve(event) {
    event.preventDefault();
    if (state.loading || state.reserving || !$("reservation-form").reportValidity()) return;
    let payload;
    try {
      const start = new Date($("start-time").value);
      const end = new Date($("end-time").value);
      if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime())) throw new Error("Choose a valid start and end time.");
      if (end <= start) throw new Error("End time must be after start time.");
      if (end - start > 8 * 60 * 60 * 1000) throw new Error("Reservations cannot exceed 8 hours.");
      if (start.getTime() < Date.now() - 60000) throw new Error("Start time cannot be in the past.");
      payload = { user_id: positiveId("reservation-user"), charger_id: positiveId("reservation-charger"), start_time: start.toISOString(), end_time: end.toISOString() };
    } catch (error) { message("reservation-message", error.message, "error"); return; }
    state.reserving = true;
    $("reservation-form").setAttribute("aria-busy", "true");
    $("reserve-button").disabled = true;
    $("reserve-button").textContent = "Confirming…";
    $("reservation-charger").disabled = true;
    $("refresh-dashboard").disabled = true;
    message("reservation-message", "Checking your time with the Reservation Service…");
    try {
      const data = await api("reservation", "/reservations", { method: "POST", body: JSON.stringify(payload) });
      if (!Number.isInteger(data.reservation_id) || data.status !== "confirmed") throw new Error("The reservation could not be verified. Check with your team before submitting again.");
      message("reservation-message", `Reservation #${data.reservation_id} confirmed for charger #${data.charger_id}. ${new Date(data.start_time).toLocaleString()} – ${new Date(data.end_time).toLocaleString()}.`, "success");
      // A future booking does not change current equipment status.
    } catch (error) {
      message("reservation-message", error.status === 409 ? `This time could not be booked. ${error.message} Try another time or charger.` : error.message, "error");
    } finally {
      state.reserving = false;
      $("reservation-form").setAttribute("aria-busy", "false");
      $("reserve-button").textContent = "Confirm reservation";
      $("refresh-dashboard").disabled = false;
      renderChargers();
    }
  }

  function renderQueue(entries) {
    $("queue-list").replaceChildren();
    $("queue-summary").textContent = entries.length ? `${entries.length} driver${entries.length === 1 ? "" : "s"} waiting · earliest entry first` : "No one is waiting at this station.";
    const userId = Number($("queue-user").value);
    for (const entry of entries) {
      const row = element("li");
      row.append(element("span", "queue-position", entry.position), element("span", "", `User #${entry.user_id}`));
      if (entry.user_id === userId) row.append(element("span", "badge available", "You"));
      $("queue-list").append(row);
    }
  }

  async function fetchQueue(stationId) {
    const data = await api("queue", `/queues/${stationId}`);
    if (!Array.isArray(data.queue) || data.queue.some((entry) => !Number.isInteger(entry.user_id) || !Number.isInteger(entry.position))) throw new Error("The queue response could not be read.");
    renderQueue(data.queue);
    return data.queue;
  }

  async function loadQueue(checkUser = false) {
    if (state.loading || state.queueBusy || !$("queue-station").value) return;
    let userId;
    if (checkUser) {
      if (!$("queue-user").reportValidity()) return;
      try { userId = positiveId("queue-user"); }
      catch (error) { message("queue-message", error.message, "error"); return; }
    }
    setQueueBusy(true);
    $("queue-list").replaceChildren();
    $("queue-summary").textContent = "Loading waiting queue…";
    if (checkUser) message("queue-message");
    try {
      const entries = await fetchQueue(Number($("queue-station").value));
      if (checkUser) {
        const entry = entries.find((item) => item.user_id === userId);
        message("queue-message", entry ? `User #${userId}: you are #${entry.position} in this station’s waiting queue.` : `User #${userId} is not currently waiting at this station. Assigned and cancelled history is not available from this endpoint.`, entry ? "success" : "info");
      }
    } catch (error) {
      $("queue-summary").textContent = "Queue information is unavailable. Your position is unknown.";
      message("queue-message", error.message, "error");
    } finally { setQueueBusy(false); }
  }

  async function changeQueue(action, event) {
    event?.preventDefault();
    if (state.queueBusy || !$("queue-form").reportValidity()) return;
    let userId;
    try { userId = positiveId("queue-user"); }
    catch (error) { message("queue-message", error.message, "error"); return; }
    const stationId = Number($("queue-station").value);
    setQueueBusy(true);
    message("queue-message", action === "join" ? "Joining the waiting queue…" : "Leaving the waiting queue…");
    try {
      const data = await api("queue", `/queues/${stationId}/${action}${action === "leave" ? `?user_id=${userId}` : ""}`, {
        method: action === "join" ? "POST" : "DELETE",
        ...(action === "join" ? { body: JSON.stringify({ user_id: userId }) } : {}),
      });
      if (!data.queue_entry || data.queue_entry.user_id !== userId || data.queue_entry.status !== (action === "join" ? "waiting" : "cancelled")) throw new Error("The queue change could not be verified. Check your status before trying again.");
      message("queue-message", action === "join" ? "You joined the waiting queue. This does not yet reserve a charger." : "You have left the waiting queue.", "success");
      try { await fetchQueue(stationId); }
      catch { $("queue-list").replaceChildren(); $("queue-summary").textContent = "Your change was saved, but the updated queue could not be loaded. Use Refresh queue."; }
    } catch (error) { message("queue-message", error.message, "error"); }
    finally { setQueueBusy(false); }
  }

  function localInputTime(date) {
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }

  const initialStart = new Date(Math.ceil((Date.now() + 15 * 60000) / (15 * 60000)) * 15 * 60000);
  $("start-time").value = localInputTime(initialStart);
  $("end-time").value = localInputTime(new Date(initialStart.getTime() + 3600000));
  $("refresh-dashboard").addEventListener("click", loadDashboard);
  $("reservation-charger").addEventListener("change", markSelectedCharger);
  $("reservation-form").addEventListener("submit", reserve);
  $("queue-form").addEventListener("submit", (event) => changeQueue("join", event));
  $("leave-button").addEventListener("click", () => changeQueue("leave"));
  $("check-queue-button").addEventListener("click", () => loadQueue(true));
  $("refresh-queue").addEventListener("click", () => loadQueue());
  $("queue-station").addEventListener("change", () => { message("queue-message"); loadQueue(); });
  $("queue-user").addEventListener("input", () => {
    message("queue-message");
    document.querySelectorAll("#queue-list .badge").forEach((badge) => badge.remove());
  });
  loadDashboard();
})();
