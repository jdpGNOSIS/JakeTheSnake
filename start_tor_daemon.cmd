@echo off
title Tor Daemon - JakeTheSnake
set "TOR_DIR=%USERPROFILE%\Tor Browser\Browser\TorBrowser\Tor"
set "TOR_DATA=%USERPROFILE%\Tor Browser\Browser\TorBrowser\Data\Tor"
echo Starting Tor daemon for JakeTheSnake...
"%TOR_DIR%\tor.exe" --DataDirectory "%TOR_DATA%" --GeoIPFile "%TOR_DIR%\geoip" --GeoIPv6File "%TOR_DIR%\geoip6" --defaults-torrc "%TOR_DATA%\torrc-defaults" -f "%TOR_DATA%\torrc"
echo Tor daemon stopped.
pause
