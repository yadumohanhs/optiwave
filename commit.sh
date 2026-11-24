#!/usr/bin/env bash
# ==============================================================================
# OptiWave GitHub Automation Script
# ==============================================================================
# One-command workflow:
#   1. Stages all changes (git add -A)
#   2. Commits with a provided message (or auto timestamp)
#   3. Creates the GitHub repository as PUBLIC or PRIVATE (if not created yet)
#   4. Pushes code to GitHub upstream
#
# Usage Examples:
#   ./commit.sh "Initial commit" --public
#   ./commit.sh "Initial commit" --private
#   ./commit.sh "Initial commit" --public --token ghp_yourTokenHere
#   ./commit.sh -m "Fix bugs" --push
# ==============================================================================

set -e

# Terminal colors
BOLD='\033[1m'
CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
MAGENTA='\033[0;35m'
NC='\033[0m' # No Color

# Ensure inside a git repository
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo -e "${YELLOW}[*] Initializing new Git repository...${NC}"
    git init
    git branch -M main
fi

BRANCH=$(git branch --show-current 2>/dev/null || true)
[ -z "$BRANCH" ] && BRANCH="main"
REPO_ROOT=$(git rev-parse --show-toplevel)
cd "$REPO_ROOT"

# Ensure author identity is set
if [ -z "$(git config user.name 2>/dev/null || true)" ]; then
    git config user.name "yadumohanhs"
fi
if [ -z "$(git config user.email 2>/dev/null || true)" ]; then
    git config user.email "yadumohanhs@users.noreply.github.com"
fi

DEFAULT_REPO_NAME=$(basename "$REPO_ROOT")
TARGET_REPO_NAME="$DEFAULT_REPO_NAME"
TARGET_OWNER="yadumohanhs"

VISIBILITY=""       # "public" or "private"
DO_PUSH=false
TOKEN="${GITHUB_TOKEN:-${GH_TOKEN:-}}"
COMMIT_MSG=""

# Parse flags & arguments
while [[ $# -gt 0 ]]; do
    case "$1" in
        --public)
            VISIBILITY="public"
            DO_PUSH=true
            shift
            ;;
        --private)
            VISIBILITY="private"
            DO_PUSH=true
            shift
            ;;
        -p|--push)
            DO_PUSH=true
            shift
            ;;
        --token)
            TOKEN="$2"
            shift 2
            ;;
        --token=*)
            TOKEN="${1#*=}"
            shift
            ;;
        -m|--message)
            COMMIT_MSG="$2"
            shift 2
            ;;
        --repo)
            TARGET_REPO_NAME="$2"
            shift 2
            ;;
        *)
            if [ -z "$COMMIT_MSG" ]; then
                COMMIT_MSG="$1"
            else
                COMMIT_MSG="$COMMIT_MSG $1"
            fi
            shift
            ;;
    esac
done

echo -e "${CYAN}${BOLD}====================================================${NC}"
echo -e "${CYAN}${BOLD}       OptiWave GitHub Stage, Commit & Push         ${NC}"
echo -e "${CYAN}${BOLD}====================================================${NC}"
echo -e "📍 Repository Directory : ${BLUE}${REPO_ROOT}${NC}"
echo -e "🌿 Git Branch           : ${GREEN}${BRANCH}${NC}"
if [ -n "$VISIBILITY" ]; then
    echo -e "🌐 Target Visibility   : ${MAGENTA}${VISIBILITY^^}${NC}"
fi

# 1. Stage all files
echo -e "\n${BLUE}[1/4] Staging all files (git add -A)...${NC}"
git add -A
git status -s

# 2. Commit
if [ -z "$COMMIT_MSG" ]; then
    DEFAULT_MSG="Update: $(date '+%Y-%m-%d %H:%M:%S')"
    echo -ne "\n${YELLOW}Enter commit message${NC} [Default: '${DEFAULT_MSG}']: "
    read -r USER_INPUT
    COMMIT_MSG="${USER_INPUT:-$DEFAULT_MSG}"
fi

echo -e "\n${BLUE}[2/4] Committing changes...${NC}"
if git diff-index --quiet HEAD -- 2>/dev/null; then
    echo -e "${YELLOW}[!] Working tree clean, nothing new to commit.${NC}"
else
    git commit -m "$COMMIT_MSG"
    echo -e "${GREEN}[✓] Committed successfully: \"${COMMIT_MSG}\"${NC}"
fi

# 3. Configure Remote & Repository on GitHub if requested
EXISTING_ORIGIN=$(git remote get-url origin 2>/dev/null || true)
if [ -z "$EXISTING_ORIGIN" ]; then
    DEFAULT_ORIGIN="https://github.com/${TARGET_OWNER}/${TARGET_REPO_NAME}.git"
    git remote add origin "$DEFAULT_ORIGIN"
    EXISTING_ORIGIN="$DEFAULT_ORIGIN"
fi

# Extract owner and repo name from remote URL
if [[ "$EXISTING_ORIGIN" =~ github\.com[:/]([^/]+)/([^/\.]+)(\.git)? ]]; then
    TARGET_OWNER="${BASH_REMATCH[1]}"
    TARGET_REPO_NAME="${BASH_REMATCH[2]}"
fi

# 4. Push / Create Repository
if [ "$DO_PUSH" = true ] || [ -n "$VISIBILITY" ]; then
    echo -e "\n${BLUE}[3/4] Checking GitHub repository status (${TARGET_OWNER}/${TARGET_REPO_NAME})...${NC}"
    
    # Check if repo exists on GitHub (200 = exists, 404 = does not exist)
    REPO_HTTP_STATUS=$(curl -s -o /dev/null -w "%{http_code}" "https://api.github.com/repos/${TARGET_OWNER}/${TARGET_REPO_NAME}" || echo "000")

    if [ "$REPO_HTTP_STATUS" = "404" ] && [ -n "$VISIBILITY" ]; then
        echo -e "${YELLOW}[*] Repository does not exist on GitHub yet.${NC}"
        echo -e "${BLUE}[*] Creating new ${MAGENTA}${VISIBILITY}${BLUE} repository on GitHub...${NC}"

        IS_PRIVATE=false
        [ "$VISIBILITY" = "private" ] && IS_PRIVATE=true

        # Option A: Use GitHub CLI (gh) if authenticated
        if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
            echo -e "${GREEN}[*] Using GitHub CLI (gh) to create repo...${NC}"
            gh repo create "${TARGET_OWNER}/${TARGET_REPO_NAME}" "--${VISIBILITY}" --source=. --remote=origin --push || true
        else
            # Option B: Use GitHub REST API with Personal Access Token
            if [ -z "$TOKEN" ]; then
                echo -e "\n${YELLOW}GitHub Personal Access Token (PAT) required to create the repository.${NC}"
                echo -e "Create one in 10 seconds at: ${CYAN}https://github.com/settings/tokens/new?scopes=repo${NC}"
                echo -ne "${BOLD}Paste your GitHub Token: ${NC}"
                read -rs TOKEN
                echo
            fi

            if [ -n "$TOKEN" ]; then
                CREATE_PAYLOAD=$(printf '{"name":"%s","private":%s,"description":"OptiWave - Optical Disc Player & Cyberpunk Visualizer"}' "$TARGET_REPO_NAME" "$IS_PRIVATE")
                API_RES=$(curl -s -X POST \
                    -H "Authorization: Bearer ${TOKEN}" \
                    -H "Accept: application/vnd.github.v3+json" \
                    https://api.github.com/user/repos \
                    -d "$CREATE_PAYLOAD")

                if echo "$API_RES" | grep -q '"id":'; then
                    echo -e "${GREEN}[✓] Successfully created GitHub repository: https://github.com/${TARGET_OWNER}/${TARGET_REPO_NAME}${NC}"
                else
                    ERR_MSG=$(echo "$API_RES" | grep -o '"message": "[^"]*' | cut -d'"' -f4 || echo "$API_RES")
                    echo -e "${YELLOW}[!] GitHub API note: ${ERR_MSG}${NC}"
                fi
            fi
        fi
    fi

    # 4. Push upstream
    echo -e "\n${BLUE}[4/4] Pushing code to GitHub (origin/${BRANCH})...${NC}"
    
    if [ -n "$TOKEN" ]; then
        # Use token for authentication
        AUTH_REMOTE="https://${TOKEN}@github.com/${TARGET_OWNER}/${TARGET_REPO_NAME}.git"
        git push -u "$AUTH_REMOTE" "$BRANCH"
        # Reset remote URL to remove token from .git/config
        git remote set-url origin "https://github.com/${TARGET_OWNER}/${TARGET_REPO_NAME}.git"
    else
        git push -u origin "$BRANCH"
    fi

    echo -e "\n${GREEN}${BOLD}====================================================${NC}"
    echo -e "${GREEN}${BOLD}   ✓ All changes pushed to GitHub successfully!    ${NC}"
    echo -e "${GREEN}${BOLD}   🌐 https://github.com/${TARGET_OWNER}/${TARGET_REPO_NAME} ${NC}"
    echo -e "${GREEN}${BOLD}====================================================${NC}"
else
    echo -e "\n${YELLOW}Local commit complete!${NC}"
    echo -e "To push to GitHub as a ${GREEN}public${NC} or ${MAGENTA}private${NC} repo in a single command, run:"
    echo -e "   ${CYAN}./commit.sh \"${COMMIT_MSG}\" --public${NC}"
    echo -e "   ${CYAN}./commit.sh \"${COMMIT_MSG}\" --private${NC}"
fi
