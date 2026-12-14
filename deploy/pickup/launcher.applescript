on open location pickupURL
    -- Never send arbitrary protocol input to Terminal's interactive shell.
    if pickupURL does not start with "gamcp-pickup://collect/" then return
    if (length of pickupURL) is not 59 then return
    repeat with ch in (characters 24 thru 59 of pickupURL)
        if "0123456789abcdef-" does not contain (contents of ch) then return
    end repeat
    set helper to POSIX path of (path to resource "collect")
    set launchCommand to "exec " & quoted form of helper & " " & quoted form of pickupURL
    tell application "Terminal"
        activate
        do script launchCommand
    end tell
end open location
