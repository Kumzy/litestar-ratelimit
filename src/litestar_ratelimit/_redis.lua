-- The algorithms of _algorithms.py, which explains them. Keep both the same, down to the order of the operations.
--
-- KEYS: one distinct key per check.
-- ARGV: 1 to consume or 0 to peek; the time in microseconds, or '' for that of the server (tests set it);
--       then the algorithm, amount, window in seconds, capacity and cost of each check.
-- Returns {allowed, remaining, replenish_after, retry_after} for each check. The last two are in milliseconds, or nil:
-- Redis truncates numbers to integers, so nothing else than a whole number can be returned as is.
--
-- A moving window is a list of times. Only its length is read, and the entries that matter: the state here is the number
-- of entries that have expired, to drop on the next write, and of those that have not. The other states are numbers in a
-- string.

local TOLERANCE = 2e-15
-- unpack() fails on a few thousand values
local PUSH_SIZE = 1000

local consuming = ARGV[1] == '1'
local now = tonumber(ARGV[2])
-- Keys expire with their state. If the time is not the server's, they must outlive it.
local shortest_expiry = 3600000
if not now then
    local time = redis.call('TIME')
    now = tonumber(time[1]) * 1e6 + tonumber(time[2])
    shortest_expiry = 1
end

local function read(check)
    if check.algorithm == 'moving-window' then
        return {expired = 0, length = redis.call('LLEN', check.key)}
    end
    local state = {}
    for number in string.gmatch(redis.call('GET', check.key) or '', '%S+') do
        state[#state + 1] = tonumber(number)
    end
    return state
end

local function entry(check, index)
    return tonumber(redis.call('LINDEX', check.key, index))
end

local function advance(check, state)
    local window = check.window
    if check.algorithm == 'fixed-window' then
        if state[1] and now < state[1] + window then
            return state
        end
        return {now, 0}
    elseif check.algorithm == 'moving-window' then
        -- bisect_right
        local low, high = 0, state.length
        while low < high do
            local middle = math.floor((low + high) / 2)
            if now - window < entry(check, middle) then
                high = middle
            else
                low = middle + 1
            end
        end
        return {expired = low, length = state.length - low}
    elseif check.algorithm == 'sliding-window' then
        local start = math.floor(now / window) * window
        if not state[1] or state[1] + window < start then
            return {start, 0, 0}
        elseif state[1] >= start then
            return state
        end
        return {start, state[3], 0}
    else
        if not state[1] then
            return {now, 0}
        end
        return {now, math.max(0, state[2] - (now - state[1]) * check.amount)}
    end
end

local function hits(units, most, window)
    return math.ceil((units - most * window * TOLERANCE) / window)
end

local function remaining(check, state)
    local window = check.window
    local used
    if check.algorithm == 'fixed-window' then
        used = state[2]
    elseif check.algorithm == 'moving-window' then
        used = state.length
    elseif check.algorithm == 'sliding-window' then
        local start, previous, current = state[1], state[2], state[3]
        used = current + hits(previous * (start + window - now), previous, window)
    else
        used = hits(state[2], check.capacity, window)
    end
    return math.max(0, math.floor(check.capacity - used))
end

-- In milliseconds, unlike in Python.
local function wait(check, state, cost)
    local window = check.window
    local room = check.capacity - cost
    local delay
    if check.algorithm == 'fixed-window' then
        delay = state[1] + window - now
    elseif check.algorithm == 'moving-window' then
        delay = entry(check, state.expired + state.length - room - 1) + window - now
    elseif check.algorithm == 'sliding-window' then
        local start, previous, current = state[1], state[2], state[3]
        local left = start + window - now
        if current <= room then
            delay = (previous * left - (room - current) * window) / previous
        else
            delay = left + (current - room) * window / current
        end
    else
        delay = (state[2] - room * window) / check.amount
    end
    return math.ceil(delay / 1000)
end

local function consume(check, state)
    if check.algorithm == 'fixed-window' then
        return {state[1], state[2] + check.cost}
    elseif check.algorithm == 'moving-window' then
        -- the log must stay sorted, even if the clock went back
        local last = now
        if state.length > 0 then
            last = math.max(now, entry(check, state.expired + state.length - 1))
        end
        return {expired = state.expired, length = state.length + check.cost, last = last}
    elseif check.algorithm == 'sliding-window' then
        return {state[1], state[2], state[3] + check.cost}
    else
        return {now, state[2] + check.cost * check.window}
    end
end

local function expiry(check, state)
    if check.algorithm == 'fixed-window' then
        return state[1] + check.window
    elseif check.algorithm == 'moving-window' then
        return state.last + check.window
    elseif check.algorithm == 'sliding-window' then
        return state[1] + 2 * check.window
    else
        return state[1] + state[2] / check.amount
    end
end

local function write(check, state)
    local milliseconds = math.max(shortest_expiry, math.ceil((expiry(check, state) - now) / 1000))
    local expire_after = string.format('%.0f', milliseconds)
    if check.algorithm == 'moving-window' then
        redis.call('LTRIM', check.key, state.expired, -1)
        state.expired = 0
        local times = {}
        for index = 1, math.min(check.cost, PUSH_SIZE) do
            times[index] = string.format('%.17g', state.last)
        end
        for pushed = 0, check.cost - 1, PUSH_SIZE do
            redis.call('RPUSH', check.key, unpack(times, 1, math.min(PUSH_SIZE, check.cost - pushed)))
        end
        redis.call('PEXPIRE', check.key, expire_after)
    else
        local numbers = {}
        for index, number in ipairs(state) do
            numbers[index] = string.format('%.17g', number)
        end
        redis.call('SET', check.key, table.concat(numbers, ' '), 'PX', expire_after)
    end
end

local checks, states, allowed = {}, {}, {}
local all_allowed = true
for index, key in ipairs(KEYS) do
    local first = 3 + (index - 1) * 5
    local check = {
        key = key,
        algorithm = ARGV[first],
        amount = tonumber(ARGV[first + 1]),
        window = tonumber(ARGV[first + 2]) * 1e6,
        capacity = tonumber(ARGV[first + 3]),
        cost = tonumber(ARGV[first + 4])
    }
    checks[index] = check
    states[index] = advance(check, read(check))
    allowed[index] = check.cost <= remaining(check, states[index])
    all_allowed = all_allowed and allowed[index]
end

local outcomes = {}
for index, check in ipairs(checks) do
    if consuming and all_allowed and check.cost > 0 then
        states[index] = consume(check, states[index])
        write(check, states[index])
    end
    local state = states[index]
    local left = remaining(check, state)
    -- false becomes nil, which would end the array
    outcomes[index] = {
        allowed[index] and 1 or 0,
        left,
        left < check.capacity and wait(check, state, left + 1),
        not allowed[index] and check.cost <= check.capacity and wait(check, state, check.cost)
    }
end
return outcomes
