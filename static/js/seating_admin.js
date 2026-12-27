(() => {
    'use strict';

    const data = JSON.parse(document.getElementById('seating-data').textContent);
    const assignments = {...data.assignments};
    const guests = data.guests;
    const manualGuests = data.manual_guests;
    const tableNames = data.table_names;
    const renameDialog = document.getElementById('rename-table-dialog');
    const tableNameInput = document.getElementById('table-name');
    const swapButton = document.getElementById('swap-tables');
    const swapDialog = document.getElementById('swap-table-dialog');
    const swapFrom = document.getElementById('swap-from-table');
    const swapTo = document.getElementById('swap-to-table');
    const defaultName = data.saved_charts[0].name;
    const savedCharts = new Map(data.saved_charts.map(chart => [chart.name, chart.version]));
    const saveButton = document.getElementById('save-chart');
    const saveAsButton = document.getElementById('save-as-chart');
    const saveAsDialog = document.getElementById('save-as-dialog');
    const saveAsName = document.getElementById('save-as-name');
    const savedChartSelect = document.getElementById('saved-chart');
    const loadButton = document.getElementById('load-chart');
    const printLink = document.getElementById('print-chart');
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
    let renamedTable = null;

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
            ? chartStatus(`Saved ${new Date(data.updated_at).toLocaleString()}.`)
            : chartStatus('Not saved yet.');
    }

    function chartStatus(message) {
        return `${data.name}: ${message}`;
    }

    function chartUrl(name) {
        const url = new URL(location.pathname, location.origin);
        if (name) url.searchParams.set('name', name);
        return url;
    }

    function renderChartOptions() {
        const names = document.getElementById('saved-chart-names');
        const namedSaves = [...savedCharts.keys()].filter(name => name !== defaultName);
        const sortedNames = [defaultName, ...namedSaves.sort((a, b) => a.localeCompare(b))];
        savedChartSelect.replaceChildren(...sortedNames.map(name => new Option(name, name)));
        names.replaceChildren(...sortedNames.map(name => new Option(name, name)));
        savedChartSelect.value = data.name;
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
            status.textContent = chartStatus('Unsaved changes. Save chart to share these edits.');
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

    function tableLabel(table) {
        return tableNames[table] || `Table ${table}`;
    }

    function fillTableOptions(select, placeholder) {
        select.replaceChildren(new Option(placeholder, ''));
        for (let table = 1; table <= 6; table += 1) {
            const label = tableNames[table] ? `Table ${table}: ${tableNames[table]}` : tableLabel(table);
            select.add(new Option(label, table));
        }
    }

    function swapEntries(entries, first, second) {
        const firstValue = entries[first];
        const secondValue = entries[second];
        if (secondValue === undefined) delete entries[first];
        else entries[first] = secondValue;
        if (firstValue === undefined) delete entries[second];
        else entries[second] = firstValue;
    }

    function seatLabel(seat) {
        const index = Number(seat) - 1;
        return `${tableLabel(Math.floor(index / 16) + 1)}, Seat ${index % 16 + 1}`;
    }

    function openTableRename(table) {
        renamedTable = table;
        document.getElementById('rename-table-title').textContent = `Rename Table ${table}`;
        tableNameInput.value = tableNames[table] || '';
        renameDialog.showModal();
        tableNameInput.select();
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
            heading.className = 'h4 serif-font table-heading mb-0';
            const label = tableLabel(table);
            heading.textContent = label;
            const renameButton = document.createElement('button');
            renameButton.type = 'button';
            renameButton.className = 'btn btn-sm btn-outline-secondary flex-shrink-0';
            renameButton.textContent = 'Rename';
            renameButton.setAttribute('aria-label', `Rename Table ${table}`);
            renameButton.dataset.renameTable = table;
            renameButton.disabled = saving;
            renameButton.addEventListener('click', () => openTableRename(table));
            const header = document.createElement('div');
            header.className = 'd-flex align-items-center justify-content-between gap-2 mb-2';
            header.append(heading, renameButton);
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
                button.setAttribute('aria-label', `${label}, ${button.textContent}`);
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
            occupancy.textContent = `${occupied} / 16 chairs filled`;
            occupancy.setAttribute('aria-label', `${label}: ${occupied} of 16 chairs filled`);
            body.append(header, grid);
            card.append(body);
            column.append(card);
            tables.append(column);
        }
        document.getElementById('seated-count').textContent =
            `${Object.keys(assignments).length} / 96 seats assigned`;
        saveButton.disabled = saving || !dirty || conflict;
        saveAsButton.disabled = saving;
        swapButton.disabled = saving;
        savedChartSelect.disabled = saving;
        loadButton.disabled = saving;
        addGuestButton.disabled = saving;
        renderGuestList();
    }

    swapButton.addEventListener('click', () => {
        fillTableOptions(swapFrom, 'Choose the first table');
        fillTableOptions(swapTo, 'Choose the second table');
        swapTo.setCustomValidity('');
        swapDialog.showModal();
    });
    for (const select of [swapFrom, swapTo]) {
        select.addEventListener('change', () => swapTo.setCustomValidity(''));
    }
    document.getElementById('cancel-swap-tables').addEventListener('click', () => swapDialog.close());
    document.getElementById('swap-table-form').addEventListener('submit', event => {
        event.preventDefault();
        if (saving) return;
        const first = Number(swapFrom.value);
        const second = Number(swapTo.value);
        if (first === second) {
            swapTo.setCustomValidity('Choose two different tables.');
            swapTo.reportValidity();
            return;
        }
        for (let seat = 1; seat <= 16; seat += 1) {
            swapEntries(assignments, (first - 1) * 16 + seat, (second - 1) * 16 + seat);
        }
        swapEntries(tableNames, first, second);
        swapDialog.close();
        markChartEdited();
    });

    document.getElementById('cancel-rename-table').addEventListener('click', () => renameDialog.close());
    document.getElementById('rename-table-form').addEventListener('submit', event => {
        event.preventDefault();
        const name = tableNameInput.value.trim();
        renameDialog.close();
        if (name === (tableNames[renamedTable] || '')) return;
        if (name) tableNames[renamedTable] = name;
        else delete tableNames[renamedTable];
        markChartEdited();
        tables.querySelector(`[data-rename-table="${renamedTable}"]`).focus();
    });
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
    window.addEventListener('beforeunload', event => {
        if (dirty) {
            event.preventDefault();
            event.returnValue = '';
        }
    });
    async function saveChart(name, version) {
        saving = true;
        error.hidden = true;
        status.textContent = chartStatus('Saving...');
        render();
        let result;
        try {
            const response = await fetch(chartUrl(''), {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                credentials: 'same-origin',
                body: JSON.stringify({
                    csrf_token: data.csrf_token,
                    name,
                    version,
                    assignments,
                    manual_guests: manualGuests,
                    table_names: tableNames
                })
            });
            result = await response.json();
            if (!response.ok) {
                if (name === data.name) conflict = response.status === 409;
                throw new Error(result.error || 'The chart could not be saved.');
            }
        } catch (saveError) {
            status.textContent = chartStatus('Your changes have NOT been saved.');
            error.textContent = `${saveError.message} Your local edits remain on this page.`;
            error.hidden = false;
            saving = false;
            render();
            return;
        }

        data.name = name;
        data.version = result.version;
        data.updated_at = result.updated_at;
        savedCharts.set(name, result.version);
        dirty = false;
        conflict = false;
        saving = false;
        status.textContent = savedStatus();
        renderChartOptions();
        const url = chartUrl(name);
        const editorUrl = url.pathname + url.search;
        url.searchParams.set('print', '1');
        printLink.href = url;
        render();
        history.replaceState(history.state, '', editorUrl);
    }

    saveButton.addEventListener('click', () => {
        if (!saving && dirty && !conflict) saveChart(data.name, data.version);
    });
    saveAsButton.addEventListener('click', () => {
        saveAsName.value = data.name;
        saveAsName.setCustomValidity('');
        saveAsDialog.showModal();
        saveAsName.select();
    });
    saveAsName.addEventListener('input', () => saveAsName.setCustomValidity(''));
    document.getElementById('cancel-save-as').addEventListener('click', () => saveAsDialog.close());
    document.getElementById('save-as-form').addEventListener('submit', event => {
        event.preventDefault();
        if (saving) return;
        const enteredName = saveAsName.value.trim();
        const name = enteredName.toLowerCase() === defaultName.toLowerCase()
            ? defaultName : enteredName;
        if (!name) {
            saveAsName.setCustomValidity('Enter a chart name.');
            saveAsName.reportValidity();
            return;
        }
        if (savedCharts.get(name) != null && !confirm(`Overwrite the saved chart "${name}"?`)) return;
        saveAsDialog.close();
        saveChart(name, savedCharts.get(name) ?? null);
    });

    renderChartOptions();
    status.textContent = savedStatus();
    render();
})();
