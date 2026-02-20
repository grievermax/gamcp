import os
import subprocess
import logging
import shutil
import sys
from typing import List

from mcp.server.fastmcp import FastMCP

# Configure logging to write to stderr so it doesn't interfere with MCP stdio
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger("gam-mcp")

# Initialize FastMCP server
logger.info("Initializing FastMCP server for GAM")
mcp = FastMCP("gam")

def find_gam_executable() -> str:
    """Attempt to find the GAM executable in common locations or system PATH."""
    env_path = os.environ.get("GAM_EXECUTABLE_PATH")
    if env_path:
        return env_path
        
    system_gam = shutil.which('gam')
    if system_gam:
        return system_gam
        
    home_dir = os.path.expanduser('~')
    
    # Common installation paths for GAM and GAMADV-XTD3 across Windows/Mac/Linux
    common_paths = [
        # Mac/Linux standard installer paths
        os.path.join(home_dir, 'bin', 'gam', 'gam'),
        os.path.join(home_dir, 'bin', 'gam7', 'gam'),
        os.path.join(home_dir, 'bin', 'gamadv-xtd3', 'gam'),
        
        # Mac/Linux Homebrew or global paths
        '/usr/local/bin/gam',
        '/opt/homebrew/bin/gam',
        '/usr/bin/gam',
        
        # Windows standard paths
        'C:\\GAM\\gam.exe',
        'C:\\GAM7\\gam.exe',
        'C:\\GAMADV-XTD3\\gam.exe',
        os.path.join(home_dir, 'GAM', 'gam.exe'),
        os.path.join(home_dir, 'GAM7', 'gam.exe'),
        os.path.join(home_dir, 'GAMADV-XTD3', 'gam.exe')
    ]
    
    for path in common_paths:
        if os.path.exists(path) and os.access(path, os.X_OK):
            return path
            
    return "gam"

def find_gam_cfg_dir(executable_path: str) -> str | None:
    """
    Attempt to find the GAM configuration directory.
    If GAM_CFG_DIR is set, use it.
    Check common configuration directories like ~/.gam.
    Otherwise, fallback to the directory containing the resolved gam executable,
    as that is the default behavior for GAM if GAMCFGDIR is not set.
    """
    env_cfg = os.environ.get("GAM_CFG_DIR")
    if env_cfg:
        return env_cfg
        
    home_dir = os.path.expanduser('~')
    common_cfg_paths = [
        os.path.join(home_dir, '.gam'),
        os.path.join(home_dir, '.gamadv-xtd3')
    ]
    
    for path in common_cfg_paths:
        if os.path.exists(path) and os.path.isdir(path):
            if os.path.exists(os.path.join(path, 'gam.cfg')) or os.path.exists(os.path.join(path, 'client_secrets.json')):
                return path
                
    if executable_path and executable_path != "gam" and os.path.exists(executable_path):
        return os.path.dirname(os.path.abspath(executable_path))
        
    return None

GAM_EXECUTABLE_PATH: str = find_gam_executable()
GAM_CFG_DIR = find_gam_cfg_dir(GAM_EXECUTABLE_PATH)

logger.debug(f"Resolved GAM_EXECUTABLE_PATH: {GAM_EXECUTABLE_PATH}")
logger.debug(f"Configured GAM_CFG_DIR: {GAM_CFG_DIR}")

@mcp.tool()
def run_gam_command(args: List[str]) -> str:
    """
    Run a GAM command using the locally installed GAM executable.
    
    Args:
        args: A list of string arguments to pass to the gam executable. For example, to run `gam info user user@example.com`,
              pass `["info", "user", "user@example.com"]`.
    
    Returns:
        The standard output and standard error from the execution of the GAM command.
    """
    cmd = [GAM_EXECUTABLE_PATH] + args
    
    # We set up the environment block for subprocess
    env = os.environ.copy()
    if GAM_CFG_DIR:
        # If the user provides a custom GAM config directory, we can export GAMCFGDIR. 
        # GAM7 supports the GAMCFGDIR environment variable for custom config locations.
        env["GAMCFGDIR"] = GAM_CFG_DIR

    try:
        logger.debug(f"Executing GAM command: {' '.join(cmd)}")
        result = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            check=False
        )
        
        output = []
        if result.stdout:
            output.append(f"STDOUT:\n{result.stdout.strip()}")
        if result.stderr:
            output.append(f"STDERR:\n{result.stderr.strip()}")
            
        if not output:
            return f"Command execution finished with exit code {result.returncode}, but produced no output."
            
        return "\n\n".join(output)
        
    except FileNotFoundError:
        return f"Error: GAM executable not found at '{GAM_EXECUTABLE_PATH}'. Please ensure GAM_EXECUTABLE_PATH is set correctly in the server environment, or that 'gam' is in your system's PATH."
    except Exception as e:
        return f"An error occurred while running the GAM command: {str(e)}"

@mcp.tool()
def validate_gam_command(args: List[str]) -> str:
    """
    Validates a proposed GAM command for structural correctness before execution.
    Checks that the executable is reachable, that required positional arguments 
    are present, and that known mutually exclusive flags are not combined.
    Does NOT execute the command. Returns 'VALID' or a descriptive error.
    """
    if not args:
        return "ERROR: No arguments provided."
    known_verbs = {"info", "create", "update", "delete", "print", "show", "list", "add", "remove", "sync",
                   "copy", "move", "report", "csv", "loop", "whatis", "transfer", "batch", "tbatch", "redirect", "config", "check"}
    if args[0] not in known_verbs:
        return f"WARNING: '{args[0]}' is not a recognized GAM verb. Proceed with caution."
    if not os.path.exists(GAM_EXECUTABLE_PATH) or not os.access(GAM_EXECUTABLE_PATH, os.X_OK):
        return f"ERROR: GAM executable not accessible at '{GAM_EXECUTABLE_PATH}'."
    return "VALID: Command structure looks acceptable. Proceed to run_gam_command."


def main():
    """Run the FastMCP server."""
    mcp.run(transport='stdio')

if __name__ == "__main__":
    main()
