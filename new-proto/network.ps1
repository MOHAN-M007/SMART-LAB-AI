$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$addressesByIndex = Get-NetIPAddress | Where-Object AddressState -eq Preferred
$defaultRoutes = Get-NetRoute | Where-Object DestinationPrefix -in '0.0.0.0/0','::/0'
$neighbors = Get-NetNeighbor | Where-Object State -in 'Reachable','Stale','Probe','Delay','Permanent'
$links = foreach ($adapter in Get-NetAdapter) {
    if ($adapter.Status -ne 'Up') { continue }
    if ($adapter.InterfaceDescription -match 'Bluetooth' -or $adapter.PhysicalMediaType -match 'Bluetooth') { continue }
    if ($adapter.MediaType -match '802\.11') {
        $kind = if ($adapter.HardwareInterface) { 'Wi-Fi' } else { 'Wi-Fi hotspot' }
    } elseif ($adapter.HardwareInterface -and $adapter.MediaType -eq '802.3') {
        $kind = 'Ethernet'
    } else { continue }
    $index = $adapter.ifIndex
    $addresses = @($addressesByIndex | Where-Object InterfaceIndex -eq $index | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
    $gateways = @($defaultRoutes | Where-Object InterfaceIndex -eq $index | Select-Object -ExpandProperty NextHop)
    $peers = @($neighbors | Where-Object InterfaceIndex -eq $index |
        ForEach-Object {
            [pscustomobject]@{ ip=$_.IPAddress; mac=$_.LinkLayerAddress; state=$_.State.ToString() }
        })
    [pscustomobject]@{ name=$adapter.Name; kind=$kind; addresses=$addresses; gateways=$gateways; peers=$peers }
}
ConvertTo-Json -InputObject @($links) -Depth 5 -Compress
