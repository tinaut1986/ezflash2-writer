-- mGBA: press DOWN once, then take a screenshot after a moment
local f = 0
callbacks:add("frame", function()
  f = f + 1
  if f == 60 then emu:addKey(C.GBA_KEY.DOWN) end
  if f == 66 then emu:clearKey(C.GBA_KEY.DOWN) end
  if f == 120 then emu:screenshot("D:/Users/Tinaut1986/Source/Repos/ezflash2-writer/loader/shot.png") end
end)
