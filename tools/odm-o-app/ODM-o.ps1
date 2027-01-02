# ODM-o app: drop photos in, get the maps out. Needs Docker Desktop and the odm-o image.
# Projects live in a folder you choose: <folder>\<project>\images and <folder>\<project>\results.
# Processing runs in temporary Docker storage (much faster than reading a Windows folder).
# -SelfTest <folder of photos> runs one project without the window. -Snapshot <png> saves a picture of the window.
param([string]$SelfTest = '', [string]$Snapshot = '', [string]$SettingsFile = '')

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase, System.Windows.Forms
$ErrorActionPreference = 'Continue'
if (-not $SettingsFile) { $SettingsFile = Join-Path $env:APPDATA 'ODM-o\settings.json' }

# ---------- settings ----------
$script:cfg = [ordered]@{
    projects = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'ODM-o projects')
    image = 'odm-o'; useCard = $true; rtk = $true; resolution = '1.12'; extra = ''
}
if (Test-Path $SettingsFile) {
    $saved = Get-Content $SettingsFile -Raw | ConvertFrom-Json
    foreach ($k in @($script:cfg.Keys)) { if ($null -ne $saved.$k) { $script:cfg[$k] = $saved.$k } }
}
function Save-Settings {
    New-Item -ItemType Directory -Force (Split-Path $SettingsFile) | Out-Null
    $script:cfg | ConvertTo-Json | Set-Content $SettingsFile -Encoding UTF8
}

# ---------- projects ----------
$photoTypes = '.jpg', '.jpeg', '.tif', '.tiff', '.dng', '.png'
$outputs = 'odm_orthophoto odm_georeferencing odm_report odm_dem odm_texturing orthophoto_tiles 3d_tiles entwine_pointcloud benchmark.txt log.json'

function Get-ProjectDir($name) { Join-Path $script:cfg.projects $name }
function Get-Id($name) { 'odm-o-' + ($name.ToLower() -replace '[^a-z0-9_.-]', '-') }
function Get-State($name) {
    $f = Join-Path (Get-ProjectDir $name) 'project.json'
    if (Test-Path $f) { Get-Content $f -Raw | ConvertFrom-Json } else { [pscustomobject]@{ status = 'Ready'; detail = '' } }
}
function Set-State($name, $status, $detail = '') {
    @{ status = $status; detail = $detail } | ConvertTo-Json | Set-Content (Join-Path (Get-ProjectDir $name) 'project.json') -Encoding UTF8
}
function Get-Photos($name) {
    Get-ChildItem (Join-Path (Get-ProjectDir $name) 'images') -File -EA SilentlyContinue |
        Where-Object { $photoTypes -contains $_.Extension.ToLower() }
}

# Photos go to images\; a boundary (.geojson) or ground control file (gcp_list.txt) goes beside it.
function Add-Files($name, [string[]]$paths) {
    $dir = Get-ProjectDir $name
    New-Item -ItemType Directory -Force (Join-Path $dir 'images') | Out-Null
    $files = foreach ($p in $paths) {
        if (Test-Path -LiteralPath $p -PathType Container) { Get-ChildItem -LiteralPath $p -File -Recurse } else { Get-Item -LiteralPath $p }
    }
    $n = 0
    foreach ($f in $files) {
        if ($photoTypes -contains $f.Extension.ToLower()) { Copy-Item -LiteralPath $f.FullName (Join-Path $dir 'images') -Force; $n++ }
        elseif ($f.Extension -eq '.geojson') { Copy-Item -LiteralPath $f.FullName (Join-Path $dir 'boundary.geojson') -Force }
        elseif ($f.Name -eq 'gcp_list.txt') { Copy-Item -LiteralPath $f.FullName (Join-Path $dir 'gcp_list.txt') -Force }
        if ($script:window -and ($n % 20) -eq 0) { $script:ui.Status.Text = "Adding photos: $n"; Update-Window }
    }
    $n
}

# ---------- Docker ----------
function Test-Docker {
    docker info --format '{{.NCPU}}' 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { return 'Docker is not running. Start Docker Desktop, then try again.' }
    docker image inspect $script:cfg.image 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { return "The image '$($script:cfg.image)' is not on this PC. Build it first (see docs/build-odm-o.md)." }
    ''
}
function Get-Container($id) {
    $r = docker inspect -f '{{.State.Running}} {{.State.ExitCode}}' $id 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    $p = "$r".Split(' ')
    [pscustomobject]@{ running = ($p[0] -eq 'true'); exit = [int]$p[1] }
}
function Remove-Run($id) {
    docker rm -f "$id-in" "$id" "$id-out" 2>$null | Out-Null
    docker volume rm $id 2>$null | Out-Null
}
function Test-Card {
    docker run --rm --gpus all --entrypoint nvidia-smi $script:cfg.image -L 2>$null | Out-Null
    $LASTEXITCODE -eq 0
}

# The card image needs the driver's libraries even with --no-gpu, so a card is passed in whenever there is one.
function Test-CardImage { "$(docker image inspect -f '{{json .Config.Env}}' $script:cfg.image 2>$null)" -match 'NVIDIA_' }

function Get-OdmOptions($name) {
    $cpus = docker info --format '{{.NCPU}}' 2>$null
    $o = @('--feature-type', 'sift', '--feature-quality', 'high', '--min-num-features', '13000', '--matcher-type', 'flann',
        '--matcher-neighbors', '8', '--pc-quality', 'medium', '--skip-3dmodel', '--mesh-size', '400000', '--mesh-octree-depth', '12',
        '--crop', '3', '--gltf', '--orthophoto-resolution', "$($script:cfg.resolution)", '--orthophoto-compression', 'DEFLATE',
        '--tiles', '--build-overviews', '--cog', '--max-concurrency', "$cpus")
    if ($script:cfg.rtk) { $o += '--sfm-algorithm', 'triangulation', '--gps-accuracy', '0.05' }
    if (Test-Path (Join-Path (Get-ProjectDir $name) 'boundary.geojson')) { $o += '--boundary', '/datasets/p/boundary.geojson' }
    if ($script:cfg.extra.Trim()) { $o += $script:cfg.extra.Trim() -split '\s+' }
    $o
}

# A run is three containers in turn: copy in, process, copy out. They keep going if the app is closed.
function Start-Run($name) {
    $problem = Test-Docker
    if ($problem) { return $problem }
    if (@(Get-Photos $name).Count -lt 3) { return 'Add at least 3 photos first.' }
    if ((Test-CardImage) -and -not (Test-Card)) {
        return "This image needs an NVIDIA card, and Docker cannot find one. Build the image without card support (docker build -f Dockerfile -t odm-o .)."
    }
    $id = Get-Id $name
    Remove-Run $id
    docker volume create $id | Out-Null
    $copy = 'set -e; mkdir -p /datasets/p; cp -r /src/images /datasets/p/; for f in boundary.geojson gcp_list.txt; do if [ -f /src/$f ]; then cp /src/$f /datasets/p/; fi; done'
    docker run -d --name "$id-in" -v "$(Get-ProjectDir $name):/src:ro" -v "${id}:/datasets" --entrypoint bash $script:cfg.image -c $copy | Out-Null
    if ($LASTEXITCODE -ne 0) { return 'Docker could not start. Check that it may read the projects folder.' }
    Set-State $name 'Running' 'Copying photos into Docker'
    ''
}

function Step-Run($name) {
    $state = Get-State $name
    if ($state.status -ne 'Running') { return }
    $id = Get-Id $name; $dir = Get-ProjectDir $name
    $out = Get-Container "$id-out"; $run = Get-Container $id; $in = Get-Container "$id-in"
    if ($out) {
        if ($out.running) { return }
        if ($out.exit -ne 0) { Set-State $name 'Failed' 'Could not save the results. They are still in Docker: do not press Start again.'; return }
        $code = if ($run) { $run.exit } else { 0 }
        Remove-Run $id
        if ($code -eq 0) { Set-State $name 'Done' } else { Set-State $name 'Failed' "Processing stopped (code $code). See results\run.log." }
    }
    elseif ($run) {
        if ($run.running) {
            $last = docker logs --tail 400 $id 2>&1 | ForEach-Object { "$_" } | Select-String 'Running (\S+) stage' | Select-Object -Last 1
            if ($last) { Set-State $name 'Running' "Processing: $($last.Matches[0].Groups[1].Value)" }
            return
        }
        $results = Join-Path $dir 'results'
        New-Item -ItemType Directory -Force $results | Out-Null
        docker logs $id 2>&1 | ForEach-Object { "$_" -replace '\x1b\[[0-9;]*m', '' } | Set-Content (Join-Path $results 'run.log') -Encoding UTF8
        $copy = "set -e; cd /datasets/p; for d in $outputs; do if [ -e `$d ]; then cp -r `$d /out/; fi; done"
        docker run -d --name "$id-out" -v "${id}:/datasets" -v "${results}:/out" --entrypoint bash $script:cfg.image -c $copy | Out-Null
        Set-State $name 'Running' 'Saving results'
    }
    elseif ($in) {
        if ($in.running) { return }
        if ($in.exit -ne 0) { Remove-Run $id; Set-State $name 'Failed' 'Could not copy the photos into Docker.'; return }
        $card = @(); if (Test-Card) { $card = @('--gpus', 'all') }
        $odm = @(Get-OdmOptions $name); if (-not $card -or -not $script:cfg.useCard) { $odm += '--no-gpu' }
        docker run -d --name $id @card -v "${id}:/datasets" $script:cfg.image --project-path /datasets p @odm | Out-Null
        if ($LASTEXITCODE -ne 0) { Remove-Run $id; Set-State $name 'Failed' 'Docker could not start processing.'; return }
        Set-State $name 'Running' 'Processing: starting'
    }
    else { Set-State $name 'Failed' 'The run was removed from Docker before it finished.' }
}

function Stop-Run($name) { Remove-Run (Get-Id $name); Set-State $name 'Stopped' }

# ---------- test without the window ----------
if ($SelfTest) {
    New-Item -ItemType Directory -Force $script:cfg.projects | Out-Null
    $name = 'selftest'
    "photos added: $(Add-Files $name $SelfTest)"
    $problem = Start-Run $name
    if ($problem) { "problem: $problem"; exit 1 }
    $last = ''
    do {
        Start-Sleep 5; Step-Run $name; $s = Get-State $name
        if ($s.detail -ne $last) { "$(Get-Date -Format T) $($s.status) $($s.detail)"; $last = $s.detail }
    } while ($s.status -eq 'Running')
    "final: $($s.status) $($s.detail)"
    Get-ChildItem (Join-Path (Get-ProjectDir $name) 'results') | ForEach-Object { "  $($_.Name)" }
    exit $(if ($s.status -eq 'Done') { 0 } else { 1 })
}

# ---------- window ----------
[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="ODM-o" Width="860" Height="560" MinWidth="720" MinHeight="460" AllowDrop="True" Background="#F5F6F8" FontSize="13">
  <Window.Resources>
    <Style TargetType="Button"><Setter Property="Padding" Value="14,6"/><Setter Property="Margin" Value="0,0,8,0"/></Style>
    <Style TargetType="TextBox"><Setter Property="Padding" Value="4"/></Style>
  </Window.Resources>
  <TabControl Margin="10">
    <TabItem Header="Projects">
      <Grid Margin="10">
        <Grid.ColumnDefinitions><ColumnDefinition Width="240"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
        <DockPanel Margin="0,0,12,0">
          <DockPanel DockPanel.Dock="Bottom" Margin="0,8,0,0">
            <Button x:Name="NewProject" DockPanel.Dock="Right" Margin="8,0,0,0" Content="New"/>
            <TextBox x:Name="NewName" ToolTip="Name for a new project"/>
          </DockPanel>
          <ListBox x:Name="List"/>
        </DockPanel>
        <DockPanel Grid.Column="1">
          <StackPanel DockPanel.Dock="Top">
            <TextBlock x:Name="Title" FontSize="20" FontWeight="SemiBold"/>
            <TextBlock x:Name="Info" Margin="0,4,0,10" Foreground="#555" TextWrapping="Wrap"/>
            <Border x:Name="Drop" BorderBrush="#8A94A6" BorderThickness="2" CornerRadius="8" Background="White" Height="110">
              <TextBlock Text="Drop photos or a photo folder here" FontSize="16" Foreground="#667" HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <StackPanel Orientation="Horizontal" Margin="0,10,0,10">
              <Button x:Name="Start" Content="Start"/><Button x:Name="Stop" Content="Stop"/>
              <Button x:Name="Ortho" Content="Open orthophoto"/><Button x:Name="Folder" Content="Open folder"/>
            </StackPanel>
            <TextBlock x:Name="Status" FontWeight="SemiBold" TextWrapping="Wrap" Margin="0,0,0,6"/>
          </StackPanel>
          <TextBox x:Name="Log" IsReadOnly="True" FontFamily="Consolas" FontSize="11" VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Auto"/>
        </DockPanel>
      </Grid>
    </TabItem>
    <TabItem Header="Settings">
      <StackPanel Margin="16" MaxWidth="620" HorizontalAlignment="Left">
        <TextBlock Text="Where projects (photos and results) are stored"/>
        <DockPanel Margin="0,4,0,14" Width="600">
          <Button x:Name="Browse" DockPanel.Dock="Right" Margin="8,0,0,0" Content="Browse"/>
          <TextBox x:Name="Projects"/>
        </DockPanel>
        <CheckBox x:Name="UseCard" Content="Use the NVIDIA graphics card if there is one" Margin="0,0,0,8"/>
        <CheckBox x:Name="Rtk" Content="Photos come from an RTK drone (faster camera method)" Margin="0,0,0,14"/>
        <TextBlock Text="Orthophoto resolution (cm per pixel)"/>
        <TextBox x:Name="Resolution" Width="90" HorizontalAlignment="Left" Margin="0,4,0,14"/>
        <TextBlock Text="Extra ODM options (optional)"/>
        <TextBox x:Name="Extra" Width="600" HorizontalAlignment="Left" Margin="0,4,0,14"/>
        <TextBlock Text="Docker image"/>
        <TextBox x:Name="Image" Width="240" HorizontalAlignment="Left" Margin="0,4,0,18"/>
        <Button x:Name="Save" Content="Save settings" HorizontalAlignment="Left"/>
        <TextBlock x:Name="Saved" Margin="0,8,0,0" Foreground="#2a7"/>
      </StackPanel>
    </TabItem>
  </TabControl>
</Window>
'@
$script:window = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $xaml))
$script:ui = @{}
foreach ($n in 'NewProject', 'NewName', 'List', 'Title', 'Info', 'Drop', 'Start', 'Stop', 'Ortho', 'Folder', 'Status', 'Log',
    'Projects', 'Browse', 'UseCard', 'Rtk', 'Resolution', 'Extra', 'Image', 'Save', 'Saved') { $script:ui[$n] = $window.FindName($n) }

function Update-Window { $window.Dispatcher.Invoke([action] {}, [Windows.Threading.DispatcherPriority]::Background) }
function Get-Selected { if ($ui.List.SelectedItem) { "$($ui.List.SelectedItem.Tag)" } else { '' } }
function Get-Running {
    Get-ChildItem $script:cfg.projects -Directory -EA SilentlyContinue | Where-Object { (Get-State $_.Name).status -eq 'Running' } |
        ForEach-Object { $_.Name }
}

function Update-List($select) {
    if (-not $select) { $select = Get-Selected }
    New-Item -ItemType Directory -Force $script:cfg.projects | Out-Null
    $ui.List.Items.Clear()
    foreach ($d in Get-ChildItem $script:cfg.projects -Directory | Sort-Object LastWriteTime -Descending) {
        $item = New-Object Windows.Controls.ListBoxItem
        $item.Content = "$($d.Name)   -   $((Get-State $d.Name).status)"; $item.Tag = $d.Name; $item.Padding = 6
        [void]$ui.List.Items.Add($item)
        if ($d.Name -eq $select) { $item.IsSelected = $true }
    }
    if (-not $ui.List.SelectedItem -and $ui.List.Items.Count) { $ui.List.SelectedIndex = 0 }
    Update-Detail
}

function Update-Detail {
    $name = Get-Selected
    if (-not $name) {
        $ui.Title.Text = 'No project yet'; $ui.Info.Text = 'Drop photos here, or type a name and press New.'
        $ui.Status.Text = ''; $ui.Log.Text = ''
        foreach ($b in 'Start', 'Stop', 'Ortho', 'Folder') { $ui[$b].IsEnabled = $false }
        return
    }
    $s = Get-State $name; $dir = Get-ProjectDir $name
    $extras = @(); if (Test-Path "$dir\boundary.geojson") { $extras += 'boundary' }; if (Test-Path "$dir\gcp_list.txt") { $extras += 'ground control' }
    $ui.Title.Text = $name
    $ui.Info.Text = "$(@(Get-Photos $name).Count) photos$(if ($extras) { ', with ' + ($extras -join ' and ') })`n$dir"
    $ui.Status.Text = "$($s.status)  $($s.detail)"
    $ui.Start.IsEnabled = $s.status -ne 'Running'; $ui.Stop.IsEnabled = $s.status -eq 'Running'
    $ui.Ortho.IsEnabled = Test-Path "$dir\results\odm_orthophoto\odm_orthophoto.tif"; $ui.Folder.IsEnabled = $true
    $text = ''
    if ($s.status -eq 'Running' -and (Get-Container (Get-Id $name))) {
        $text = (docker logs --tail 40 (Get-Id $name) 2>&1 | ForEach-Object { "$_" -replace '\x1b\[[0-9;]*m', '' }) -join "`r`n"
    }
    elseif (Test-Path "$dir\results\run.log") { $text = (Get-Content "$dir\results\run.log" | Where-Object { $_ -notmatch 'M{6}' } | Select-Object -Last 40) -join "`r`n" }
    if ($ui.Log.Text -ne $text) { $ui.Log.Text = $text; $ui.Log.ScrollToEnd() }
}

function New-Project($name) {
    $name = ("$name" -replace '[^A-Za-z0-9 _.-]', '').Trim(' .')
    if (-not $name) { $name = 'Project ' + (Get-Date -Format 'yyyy-MM-dd HHmm') }
    New-Item -ItemType Directory -Force (Join-Path (Get-ProjectDir $name) 'images') | Out-Null
    $ui.NewName.Text = ''
    Update-List $name
    $name
}

$ui.NewProject.Add_Click({ New-Project $ui.NewName.Text | Out-Null })
$ui.List.Add_SelectionChanged({ if ($ui.List.SelectedItem) { Update-Detail } })
$window.Add_DragOver({ param($s, $e)
        $e.Effects = if ($e.Data.GetDataPresent([Windows.DataFormats]::FileDrop)) { 'Copy' } else { 'None' }; $e.Handled = $true })
$window.Add_Drop({ param($s, $e)
        $paths = $e.Data.GetData([Windows.DataFormats]::FileDrop)
        if (-not $paths) { return }
        $name = Get-Selected
        # a folder dropped with nothing selected, or on a finished project, starts a new project under its name
        if (-not $name -or (Get-State $name).status -ne 'Ready') {
            $name = New-Project $(if (Test-Path -LiteralPath $paths[0] -PathType Container) { Split-Path $paths[0] -Leaf } else { '' })
        }
        $n = Add-Files $name $paths
        Update-List $name
        $ui.Status.Text = "Added $n photos. Press Start." })
$ui.Start.Add_Click({
        $name = Get-Selected
        if (Get-Running) { [Windows.MessageBox]::Show('Another project is running. Wait for it or stop it first.', 'ODM-o') | Out-Null; return }
        $ui.Status.Text = 'Starting...'; Update-Window
        $problem = Start-Run $name
        if ($problem) { [Windows.MessageBox]::Show($problem, 'ODM-o') | Out-Null }
        Update-List $name })
$ui.Stop.Add_Click({
        $name = Get-Selected
        if ([Windows.MessageBox]::Show("Stop processing $name? Its progress is lost.", 'ODM-o', 'YesNo') -eq 'Yes') { Stop-Run $name; Update-List $name } })
$ui.Folder.Add_Click({ Start-Process explorer.exe "`"$(Get-ProjectDir (Get-Selected))`"" })
$ui.Ortho.Add_Click({ Invoke-Item -LiteralPath "$(Get-ProjectDir (Get-Selected))\results\odm_orthophoto\odm_orthophoto.tif" })
$ui.Browse.Add_Click({
        $d = New-Object System.Windows.Forms.FolderBrowserDialog
        $d.SelectedPath = $ui.Projects.Text
        if ($d.ShowDialog() -eq 'OK') { $ui.Projects.Text = $d.SelectedPath } })
$ui.Save.Add_Click({
        if (Get-Running) { $ui.Saved.Text = 'Wait for the running project to finish before changing settings.'; return }
        $script:cfg.projects = $ui.Projects.Text.Trim(); $script:cfg.useCard = [bool]$ui.UseCard.IsChecked
        $script:cfg.rtk = [bool]$ui.Rtk.IsChecked; $script:cfg.resolution = $ui.Resolution.Text.Trim()
        $script:cfg.extra = $ui.Extra.Text; $script:cfg.image = $ui.Image.Text.Trim()
        Save-Settings; Update-List; $ui.Saved.Text = 'Saved.' })

$ui.Projects.Text = $script:cfg.projects; $ui.UseCard.IsChecked = $script:cfg.useCard; $ui.Rtk.IsChecked = $script:cfg.rtk
$ui.Resolution.Text = $script:cfg.resolution; $ui.Extra.Text = $script:cfg.extra; $ui.Image.Text = $script:cfg.image
Update-List

$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromSeconds(4)
$timer.Add_Tick({
        $running = @(Get-Running)
        foreach ($name in $running) { Step-Run $name }
        if ($running) { Update-List } })
$timer.Start()

if ($Snapshot) {
    $window.Add_ContentRendered({
            $bmp = New-Object Windows.Media.Imaging.RenderTargetBitmap([int]$window.ActualWidth, [int]$window.ActualHeight, 96, 96, [Windows.Media.PixelFormats]::Pbgra32)
            $bmp.Render($window)
            $enc = New-Object Windows.Media.Imaging.PngBitmapEncoder
            $enc.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($bmp))
            $f = [IO.File]::Create($Snapshot); $enc.Save($f); $f.Close()
            $window.Close() })
}
[void]$window.ShowDialog()
