(() => {
    'use strict';

    const data = JSON.parse(document.getElementById('seating-data').textContent);
    const assignments = {...data.assignments};
    const guests = data.guests;
    const manualGuests = data.manual_guests;
    const saveButton = document.getElementById('save-chart');
    const addGuestButton = document.getElementById('add-guest');
    const picker = document.getElementById('guest-picker');
    const pickerName = document.getElementById('guest-picker-name');
    const suggestions = document.getElementById('guest-suggestions');
    const pickerError = document.getElementById('guest-picker-error');
    const unassignButton = document.getElementById('unassign-guest');
    const status = document.getElementById('chart-status');
    const error = document.getElementById('chart-error');
    const search = document.getElementById('guest-search');
    const guestList = document.getElementById('guest-list');
    const tables = document.getElementById('seating-tables');
    let selectedGuest = null;
    let dirty = false;
    let saving = false;
    let conflict = false;
    let draggingGuest = false;
    let scrollFrame = 0;
    let scrollSpeed = 0;
    let pickerSeat = null;

    function scrollDuringDrag() {
        window.scrollBy({top: scrollSpeed, behavior: 'instant'});
        scrollFrame = window.requestAnimationFrame(scrollDuringDrag);
    }

    function stopDragScroll() {
        window.cancelAnimationFrame(scrollFrame);
        scrollFrame = 0;
    }

    function endGuestDrag() {
        draggingGuest = false;
        stopDragScroll();
    }

    document.addEventListener('dragover', event => {
        if (!draggingGuest || saving) return;
        const edge = Math.min(100, window.innerHeight / 4);
        const distanceFromBottom = window.innerHeight - event.clientY;
        scrollSpeed = event.clientY < edge
            ? -Math.ceil(16 * (1 - event.clientY / edge))
            : distanceFromBottom < edge
                ? Math.ceil(16 * (1 - distanceFromBottom / edge))
                : 0;
        if (!scrollSpeed) {
            stopDragScroll();
        } else if (!scrollFrame) {
            scrollFrame = window.requestAnimationFrame(scrollDuringDrag);
        }
    });
    document.addEventListener('dragleave', event => {
        if (!event.relatedTarget && (
            event.clientX <= 0 || event.clientX >= window.innerWidth ||
            event.clientY <= 0 || event.clientY >= window.innerHeight
        )) {
            stopDragScroll();
        }
    });
    document.addEventListener('drop', endGuestDrag, true);
    window.addEventListener('blur', endGuestDrag);

    function savedStatus() {
        return data.updated_at
            ? `Saved ${new Date(data.updated_at).toLocaleString()}.`
            : 'No chart saved yet.';
    }

    function guestSeat(guestId) {
        return Object.keys(assignments).find(seat => assignments[seat] === guestId);
    }

    function updateSelection() {
        document.querySelectorAll('[data-guest-id]').forEach(button => {
            const selected = button.dataset.guestId === selectedGuest;
            button.classList.toggle('seating-selected', selected);
            button.setAttribute('aria-pressed', String(selected));
        });
        unassignButton.disabled = saving || !selectedGuest || !guestSeat(selectedGuest);
        document.getElementById('selection-status').textContent = selectedGuest
            ? `Selected: ${guests[selectedGuest]}. Choose a destination seat.`
            : 'No guest selected.';
    }

    function markChartEdited() {
        selectedGuest = null;
        dirty = true;
        if (!conflict) {
            status.textContent = 'Unsaved changes. Save chart to share these edits.';
            error.hidden = true;
        }
        render();
    }

    function moveGuest(guestId, destination) {
        if (saving || !Object.hasOwn(guests, guestId)) return;
        const source = guestSeat(guestId);
        if (source === destination || (!source && destination === null)) return;
        const displacedGuest = destination === null ? null : assignments[destination];
        if (source) delete assignments[source];
        if (destination !== null) assignments[destination] = guestId;
        if (displacedGuest && source) assignments[source] = displacedGuest;
        markChartEdited();
    }

    function seatLabel(seat) {
        const index = Number(seat) - 1;
        return `Table ${Math.floor(index / 16) + 1}, Seat ${index % 16 + 1}`;
    }

    function applyPickedGuest(guestId) {
        if (pickerSeat) {
            moveGuest(guestId, pickerSeat);
        } else {
            markChartEdited();
        }
        picker.close();
        (pickerSeat ? tables.querySelector(`[data-seat="${pickerSeat}"]`) : addGuestButton).focus();
    }

    function renderSuggestions() {
        const query = pickerName.value.trim().toLocaleLowerCase();
        suggestions.replaceChildren();
        pickerError.hidden = true;
        if (!pickerSeat || !query) return;
        const matches = Object.keys(guests)
            .filter(id => guests[id].toLocaleLowerCase().includes(query))
            .sort((a, b) => guests[a].localeCompare(guests[b]) || a.localeCompare(b));
        for (const id of matches) {
            const button = document.createElement('button');
            const seat = guestSeat(id);
            button.type = 'button';
            button.className = 'btn btn-outline-secondary text-start';
            button.textContent = `${guests[id]} - ${seat ? seatLabel(seat) : 'Unassigned'}`;
            button.addEventListener('click', () => applyPickedGuest(id));
            suggestions.append(button);
        }
        if (!matches.length) suggestions.textContent = 'No matching guests.';
    }

    function openGuestPicker(seat = null) {
        pickerSeat = seat;
        document.getElementById('guest-picker-title').textContent =
            seat ? `Fill ${seatLabel(seat)}` : 'Add write-in guest';
        document.getElementById('guest-picker-help').textContent = seat
            ? 'Choose a suggestion to seat or move a guest, or add a write-in.'
            : 'Write-ins only affect the seating chart and do not require a Yes RSVP.';
        pickerName.value = '';
        renderSuggestions();
        picker.showModal();
    }

    function configureGuest(button, guestId) {
        button.dataset.guestId = guestId;
        button.draggable = !saving;
        button.addEventListener('dragstart', event => {
            if (saving) {
                event.preventDefault();
                return;
            }
            event.dataTransfer.setData('text/plain', guestId);
            event.dataTransfer.effectAllowed = 'move';
            draggingGuest = true;
        });
        button.addEventListener('dragend', endGuestDrag);
    }

    function renderGuestList() {
        guestList.replaceChildren();
        const seated = new Set(Object.values(assignments));
        const unassigned = Object.keys(guests).filter(id => !seated.has(id));
        document.getElementById('unassigned-count').textContent = unassigned.length;
        const matching = unassigned.filter(id =>
            guests[id].toLocaleLowerCase().includes(search.value.trim().toLocaleLowerCase())
        ).sort((a, b) => guests[a].localeCompare(guests[b]) || a.localeCompare(b));
        matching.forEach(guestId => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'btn btn-outline-primary guest-button';
            button.textContent = guests[guestId];
            button.disabled = saving;
            configureGuest(button, guestId);
            button.addEventListener('click', () => {
                selectedGuest = selectedGuest === guestId ? null : guestId;
                updateSelection();
            });
            guestList.append(button);
        });
        if (!matching.length) {
            const message = document.createElement('p');
            message.textContent = !Object.keys(guests).length
                ? 'No eligible guests. Check the guest list and RSVP matches in the overview.'
                : !unassigned.length ? 'All guests are seated.'
                : 'No unassigned guests match this search.';
            guestList.append(message);
        }
        updateSelection();
    }

    function render() {
        tables.replaceChildren();
        for (let table = 1; table <= 6; table += 1) {
            const column = document.createElement('section');
            column.className = 'col-12 col-xl-6';
            const card = document.createElement('div');
            card.className = 'card h-100';
            const body = document.createElement('div');
            body.className = 'card-body';
            const heading = document.createElement('h2');
            heading.className = 'h4 serif-font';
            let occupied = 0;
            const grid = document.createElement('div');
            grid.className = 'seat-grid';
            const occupancy = document.createElement('div');
            occupancy.className = 'table-occupancy';
            for (let localSeat = 1; localSeat <= 16; localSeat += 1) {
                if (localSeat === 9) grid.append(occupancy);
                const seat = String((table - 1) * 16 + localSeat);
                const guestId = assignments[seat];
                if (guestId) occupied += 1;
                const button = document.createElement('button');
                button.type = 'button';
                button.dataset.seat = seat;
                button.className = `btn seat-button ${guestId ? 'btn-outline-primary' : 'btn-outline-secondary'}`;
                button.textContent = `Seat ${localSeat}: ${guestId ? guests[guestId] : 'Empty'}`;
                button.setAttribute('aria-label', `Table ${table}, ${button.textContent}`);
                button.disabled = saving;
                if (guestId) configureGuest(button, guestId);
                button.addEventListener('click', () => {
                    if (selectedGuest === guestId) {
                        selectedGuest = null;
                        updateSelection();
                    } else if (selectedGuest) {
                        moveGuest(selectedGuest, seat);
                    } else if (guestId) {
                        selectedGuest = guestId;
                        updateSelection();
                    } else {
                        openGuestPicker(seat);
                    }
                });
                button.addEventListener('dragover', event => {
                    if (!saving) event.preventDefault();
                });
                button.addEventListener('drop', event => {
                    event.preventDefault();
                    moveGuest(event.dataTransfer.getData('text/plain'), seat);
                });
                grid.append(button);
            }
            heading.textContent = `Table ${table}`;
            occupancy.textContent = `${occupied} / 16 chairs filled`;
            occupancy.setAttribute('aria-label', `Table ${table}: ${occupied} of 16 chairs filled`);
            body.append(heading, grid);
            card.append(body);
            column.append(card);
            tables.append(column);
        }
        document.getElementById('seated-count').textContent =
            `${Object.keys(assignments).length} / 96 seats assigned`;
        saveButton.disabled = saving || !dirty || conflict;
        addGuestButton.disabled = saving;
        renderGuestList();
    }

    addGuestButton.addEventListener('click', () => openGuestPicker());
    pickerName.addEventListener('input', renderSuggestions);
    pickerName.addEventListener('keydown', event => {
        const firstSuggestion = suggestions.querySelector('button');
        if (firstSuggestion && event.key === 'Enter' && !event.isComposing) {
            event.preventDefault();
            firstSuggestion.focus();
        }
    });
    document.getElementById('cancel-guest-picker').addEventListener('click', () => picker.close());
    document.getElementById('guest-picker-form').addEventListener('submit', event => {
        event.preventDefault();
        const name = pickerName.value.trim();
        if (!name || Object.keys(manualGuests).length >= 200) {
            pickerError.textContent = name ? 'The chart already has 200 write-ins.' : 'Enter a name.';
            pickerError.hidden = false;
            return;
        }
        const id = `manual:${crypto.randomUUID()}`;
        manualGuests[id] = name;
        guests[id] = name;
        applyPickedGuest(id);
    });

    search.addEventListener('input', renderGuestList);
    unassignButton.addEventListener('click', () => moveGuest(selectedGuest, null));
    const unassignedZone = document.getElementById('unassigned-zone');
    unassignedZone.addEventListener('dragover', event => {
        if (!saving) event.preventDefault();
    });
    unassignedZone.addEventListener('drop', event => {
        event.preventDefault();
        moveGuest(event.dataTransfer.getData('text/plain'), null);
    });
    document.getElementById('reload-chart').addEventListener('click', () => {
        if (saving) return;
        if (!dirty || confirm('Discard your unsaved changes and load the latest shared chart?')) {
            location.reload();
        }
    });
    window.addEventListener('beforeunload', event => {
        if (dirty) {
            event.preventDefault();
            event.returnValue = '';
        }
    });
    saveButton.addEventListener('click', async () => {
        if (saving || !dirty || conflict) return;
        saving = true;
        error.hidden = true;
        status.textContent = 'Saving shared chart...';
        render();
        try {
            const response = await fetch(location.origin + location.pathname, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                credentials: 'same-origin',
                body: JSON.stringify({
                    csrf_token: data.csrf_token,
                    version: data.version,
                    assignments,
                    manual_guests: manualGuests
                })
            });
            const result = await response.json();
            if (!response.ok) {
                conflict = response.status === 409;
                throw new Error(result.error || 'The chart could not be saved.');
            }
            data.version = result.version;
            data.updated_at = result.updated_at;
            dirty = false;
            status.textContent = savedStatus();
        } catch (saveError) {
            status.textContent = 'Your changes have NOT been saved.';
            error.textContent = `${saveError.message} Your local edits remain on this page.`;
            error.hidden = false;
        } finally {
            saving = false;
            render();
        }
    });

    status.textContent = savedStatus();
    render();
})();
