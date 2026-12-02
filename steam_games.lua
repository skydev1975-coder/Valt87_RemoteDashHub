-- steam_games.lua : read every installed Steam game (all library folders)
-- Called from Remote Dash Hub:  scan_steam(steam_path, list_dir)
--   steam_path : Steam install folder
--   list_dir   : host function, list_dir(path) -> file names joined by newlines
-- Returns one line per game:  appid <TAB> name
local function read_file(path)
  local f = io.open(path, "rb")
  if not f then return nil end
  local s = f:read("*a")
  f:close()
  return s
end

local function is_tool(appid, name)
  if appid == "228980" then return true end                 -- Steamworks Common Redistributables
  local n = name:lower()
  return n:find("^proton") or n:find("^steam linux runtime") or n:find("^steamworks")
end

function scan_steam(steam_path, list_dir)
  local libs, seen, games = {}, {}, {}

  local function add_lib(p)
    p = p:gsub("\\\\", "\\")
    local key = p:lower()
    if not seen[key] then
      seen[key] = true
      libs[#libs + 1] = p
    end
  end

  add_lib(steam_path)
  local vdf = read_file(steam_path .. "/steamapps/libraryfolders.vdf")
  if vdf then
    for p in vdf:gmatch('"path"%s+"([^"]+)"') do add_lib(p) end
  end

  for _, lib in ipairs(libs) do
    local dir = lib .. "/steamapps"
    for file in list_dir(dir):gmatch("[^\n]+") do
      if file:match("^appmanifest_%d+%.acf$") then
        local acf = read_file(dir .. "/" .. file)
        if acf then
          local appid = acf:match('"appid"%s+"(%d+)"')
          local name  = acf:match('"name"%s+"([^"]*)"')
          local flags = tonumber(acf:match('"StateFlags"%s+"(%d+)"') or "4")
          -- StateFlags bit 4 = fully installed
          if appid and name and math.floor(flags / 4) % 2 == 1 and not is_tool(appid, name) then
            games[#games + 1] = { appid = appid, name = (name:gsub('\\"', '"')) }
          end
        end
      end
    end
  end

  table.sort(games, function(a, b) return a.name:lower() < b.name:lower() end)
  local out = {}
  for _, g in ipairs(games) do out[#out + 1] = g.appid .. "\t" .. g.name end
  return table.concat(out, "\n")
end
